"""Ask a local vision model (Ollama) what each piece of on-screen text is: OCR finds and boxes the text,
the model looks at the picture and says whether to blur it, translate it, and where its Thai may go."""
import base64
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path
import time

import httpx
from PIL import Image, ImageDraw, ImageFont

ROLES = ("caption", "title", "label", "watermark", "not_text")
PLACEMENTS = ("in_place", "above", "below")
_LONG_SIDE = 896  # ~half the image tokens of 1280 px: about twice as fast, the marks stay readable
_TIMEOUT_SEC = 40
_MAX_SLOW = 2  # timeouts in a row before the judge gives up
_MAX_FRAMES = 12
_BUDGET_SEC = 150  # per video: what is not judged by then keeps the rules
_KEEP_ALIVE = "30m"  # a batch of videos loads the model once

SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "role": {"type": "string", "enum": list(ROLES)},
            "blur": {"type": "boolean"},
            "translate": {"type": "boolean"},
            "placement": {"type": "string", "enum": list(PLACEMENTS)},
            "confidence": {"type": "number"},
        },
        "required": ["n", "role", "blur", "translate", "placement", "confidence"],
    },
}

PROMPT = """This is one frame of a Chinese cooking short video that is being subtitled in Thai.
Each numbered rectangle marks text that OCR found. For every number, answer:
- role: "caption" (subtitle or step text added by the editor), "title" (big headline), "label"
  (sign, packaging, ingredient list, price), "watermark" (app or account logo, user id), or
  "not_text" (OCR mistake: a leaf, a pattern, food texture).
- blur: should the Chinese be hidden? Hide every real Chinese text a Thai viewer would see as foreign.
- translate: does a Thai viewer need its meaning? No for watermarks, brand names and decoration.
- placement: "in_place" normally; "above" or "below" only if Thai written over this text would cover
  hands, a face or the food.
- confidence: 0 to 1.
Answer with a JSON array, one object per number."""


PROMPT_EN = """This is one frame of a Chinese AI short film that is being subtitled in English.
Each numbered rectangle marks text that OCR found. For every number, answer:
- role: "caption" (subtitle or dialogue text added by the editor), "title" (big headline, film or episode
  name), "label" (sign, letter, phone screen, written note in the story), "watermark" (app or account logo,
  user id), or "not_text" (OCR mistake: hair, a pattern, a texture).
- blur: should the Chinese be hidden? Hide every real Chinese text an English-speaking viewer would see as
  foreign.
- translate: does an English-speaking viewer need its meaning? No for watermarks, brand names and decoration.
- placement: "in_place" normally; "above" or "below" only if English written over this text would cover
  a face or the action.
- confidence: 0 to 1.
Answer with a JSON array, one object per number."""


PROMPT_VI = PROMPT_EN.replace("Chinese AI short film", "Chinese short video").replace(
    "subtitled in English", "subtitled in Vietnamese").replace("English-speaking viewer", "Vietnamese viewer").replace(
    "if English written", "if Vietnamese written")


def prompt_for(lang: str = "th") -> str:
    """The judge's instructions for the subtitle language: Thai cooking clips, English films, Vietnamese."""
    return {"en": PROMPT_EN, "vi": PROMPT_VI}.get(lang, PROMPT)


@dataclass
class Verdict:
    role: str
    blur: bool
    translate: bool
    placement: str
    confidence: float


def _sample_at(track: dict, frame: int) -> dict | None:
    return next((block for i, block in track["samples"] if i == frame), None)


def pick_frames(tracks: list[dict], limit: int = _MAX_FRAMES) -> list[tuple[int, list[int]]]:
    """Frames to show the model, and the tracks visible on each: each frame added covers the most
    still-unjudged track time, so every track is seen once while frames last."""
    weight = [t["last"] - t["first"] + 1 for t in tracks]
    shown: dict[int, list[int]] = {}
    for index, track in enumerate(tracks):
        for i, _ in track["samples"]:
            shown.setdefault(i, []).append(index)
    covered: set[int] = set()
    chosen: list[tuple[int, list[int]]] = []
    while len(chosen) < limit:
        frame = max(shown, key=lambda i: (sum(weight[t] for t in shown[i] if t not in covered), -i), default=None)
        if frame is None or all(t in covered for t in shown[frame]):
            break
        chosen.append((frame, shown.pop(frame)))
        covered.update(chosen[-1][1])
    return sorted(chosen)


def mark_frame(path: Path, boxes: list[tuple[int, tuple[float, float, float, float]]]) -> bytes:
    """The frame, long side at most 896 px, with each box outlined and numbered (set-of-marks)."""
    with Image.open(path) as src:
        img = src.convert("RGB")
    scale = min(1.0, _LONG_SIDE / max(img.size))
    if scale < 1:
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(img)
    size = max(18, img.width // 28)
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    for n, (x0, y0, x1, y1) in boxes:
        rect = [x0 * img.width, y0 * img.height, x1 * img.width, y1 * img.height]
        draw.rectangle(rect, outline=(255, 0, 80), width=max(2, img.width // 300))
        label = str(n)
        tx, ty = rect[0], max(0, rect[1] - size - 4)
        draw.rectangle([tx, ty, tx + size * 0.7 * len(label) + 8, ty + size + 4], fill=(255, 0, 80))
        draw.text((tx + 4, ty), label, fill="white", font=font)
    out = BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def _parse(content: str, numbers: dict[int, int]) -> dict[int, Verdict]:
    try:
        items = json.loads(content)
    except (TypeError, ValueError):
        return {}
    if isinstance(items, dict):  # some models wrap the array
        items = next((v for v in items.values() if isinstance(v, list)), [items])
    verdicts: dict[int, Verdict] = {}
    for item in items if isinstance(items, list) else []:
        try:
            track = numbers[int(item["n"])]
            verdict = Verdict(str(item["role"]), bool(item["blur"]), bool(item["translate"]),
                              str(item["placement"]), float(item["confidence"]))
        except (KeyError, TypeError, ValueError):
            continue
        if verdict.role in ROLES and verdict.placement in PLACEMENTS:
            verdicts[track] = verdict
    return verdicts


class VisionJudge:
    def __init__(self, base_url: str, model: str, post=httpx.post, get=httpx.get, clock=time.monotonic,
                 lang: str = "th"):
        self.prompt = prompt_for(lang)
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.model = model
        self._post, self._get, self._clock = post, get, clock
        self.message = ""

    def available(self) -> bool:
        """Whether Ollama answers and has the model; otherwise .message says why and how to fix it."""
        try:
            response = self._get(f"{self.base_url}/api/tags", timeout=5)
            response.raise_for_status()
            names = {m.get("name", "") for m in response.json().get("models", [])}
        except Exception:
            self.message = "Bỏ qua AI: không kết nối được Ollama. Hãy mở Ollama."
            return False
        bare = self.model.removesuffix(":latest")
        if bare in names or f"{bare}:latest" in names:
            return True
        self.message = f"Bỏ qua AI: chưa có mô hình {self.model}. Chạy: ollama pull {self.model}"
        return False

    def judge(self, tracks: list[dict], frames: list[Path]) -> dict[int, Verdict]:
        """Verdicts keyed by track index. Never raises: what could not be judged keeps the rules."""
        verdicts: dict[int, Verdict] = {}
        slow = 0
        started = self._clock()
        for frame, indexes in pick_frames(tracks):
            if frame >= len(frames):
                continue
            if self._clock() - started >= _BUDGET_SEC:
                self.message = f"AI hết giờ sau {len(verdicts)} vùng chữ: phần còn lại theo quy tắc"
                return verdicts
            numbers = {n: t for n, t in enumerate(indexes, start=1)}
            boxes = [(n, (b["x0"], b["y0"], b["x1"], b["y1"]))
                     for n, t in numbers.items() if (b := _sample_at(tracks[t], frame))]
            try:
                image = base64.b64encode(mark_frame(frames[frame], boxes)).decode()
            except Exception:
                continue  # unreadable frame: its tracks keep the rules
            try:
                response = self._post(f"{self.base_url}/api/chat", json={
                    "model": self.model, "stream": False, "format": SCHEMA, "options": {"temperature": 0},
                    "keep_alive": _KEEP_ALIVE,
                    "messages": [{"role": "user", "content": self.prompt, "images": [image]}],
                }, timeout=_TIMEOUT_SEC)
                response.raise_for_status()
                content = response.json()["message"]["content"]
                slow = 0
            except httpx.TimeoutException:
                slow += 1
                if slow >= _MAX_SLOW:  # the model is stalling: stop rather than add minutes per frame
                    self.message = "AI dừng giữa chừng: quá chậm"
                    return verdicts
                continue  # one slow frame: its tracks keep the rules
            except Exception as exc:
                self.message = f"AI dừng giữa chừng: {exc}"[:200]
                return verdicts
            for track, verdict in _parse(content, numbers).items():
                if track not in verdicts or verdict.confidence > verdicts[track].confidence:
                    verdicts[track] = verdict
        self.message = f"AI đã phán đoán {len(verdicts)} vùng chữ"
        return verdicts
