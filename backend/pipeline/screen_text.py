"""Read Chinese text in the picture: burned-in captions to blur, and text worth a Thai note."""
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
import re
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from backend.models import CaptionBox, ScreenNote, Segment
from backend.pipeline.video import probe_media_duration, sample_frames

_EVERY_SEC = 0.5
_MAX_FRAMES = 480
_MIN_SCORE = 0.8
_HAN = re.compile(r"[一-鿿]")
_WATERMARK = re.compile(r"抖音|剪映|西瓜视频|douyin", re.I)

# A note is only for text the video wants seen: large and held on screen, or talked about.
_BIG = 0.05  # character size as a share of the frame's short side
_READABLE = 0.025
_HELD_SEC, _SPOKEN_HELD_SEC = 1.5, 1.0
_SURE_SCORE = 0.93  # Korean signs misread as Chinese score 0.85 to 0.91
_MAX_AT_ONCE = 2
_MIN_SEC, _MAX_SEC = 2.0, 8.0  # long enough to read, short enough not to sit on the picture
_TOP = 0.08  # below the YouTube app's own top bar
_NOTE_BAND = 0.09  # height a note usually takes
_BLUR_SOFTNESS = 0.02  # fade width as a share of the frame's short side
_STRIP = 0.62  # notes live above this line, the main subtitle below it
NOTE_ZONE = _STRIP


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR

    return RapidOCR(params={"Global.log_level": "error"})


def _han(text: str) -> str:
    return "".join(_HAN.findall(text))


def _overlap(text: str, other: str) -> float:
    """Share of text found, in order, in other."""
    blocks = SequenceMatcher(None, text, other, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) / max(1, len(text))


def _spoken(segments: list[Segment], at: float, margin: float) -> str:
    return _han("".join(s.zh_text for s in segments if s.start_sec - margin <= at <= s.end_sec + margin))


def text_color(rgb: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> str:
    """The fill colour of the text in a box, "#RRGGBB", or "" when it does not stand out from what is around it.

    Text colours are the ones found inside the box and hardly at all in a band around it. Of those, the fill
    is the one that touches the background least: an outline sits between it and the picture.
    """
    height, width = rgb.shape[:2]
    pad = max(2, (y1 - y0) // 2)
    ox0, oy0, ox1, oy1 = max(0, x0 - pad), max(0, y0 - pad), min(width, x1 + pad), min(height, y1 + pad)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return ""
    bins = (rgb[oy0:oy1, ox0:ox1] >> 5).astype(np.int32)
    keys = bins[..., 0] * 64 + bins[..., 1] * 8 + bins[..., 2]
    inside = np.zeros(keys.shape, bool)
    inside[y0 - oy0:y1 - oy0, x0 - ox0:x1 - ox0] = True
    in_count = np.bincount(keys[inside], minlength=512) / inside.sum()
    ring = ~inside
    out_count = np.bincount(keys[ring], minlength=512) / max(1, ring.sum())
    # A thick outline can take more of the box than the fill, so even a small share counts. Text colours are
    # (nearly) absent around the caption: a white cup or a hand reaching into the box is not.
    candidates = [k for k in np.argsort(in_count)[::-1][:10] if in_count[k] >= 0.015 and in_count[k] > 10 * out_count[k]]
    if not candidates:
        return ""
    text = np.isin(keys, candidates)
    background = ~text
    touches = background.copy()  # a pixel touches the background when one of its 4 neighbours is background
    touches[1:] |= background[:-1]
    touches[:-1] |= background[1:]
    touches[:, 1:] |= background[:, :-1]
    touches[:, :-1] |= background[:, 1:]
    edge = {k: (touches & (keys == k) & inside).sum() / max(1, ((keys == k) & inside).sum()) for k in candidates}
    fill = min(edge, key=edge.get)
    r, g, b = (int(v) for v in rgb[oy0:oy1, ox0:ox1][(keys == fill) & inside].mean(axis=0))
    if min(r, g, b) >= 220 and max(r, g, b) - min(r, g, b) < 24:
        r = g = b = 255  # compression tints white, the caption meant white
    elif max(r, g, b) <= 40:
        r = g = b = 0
    return f"#{r:02X}{g:02X}{b:02X}"


def read_frame(path: Path) -> list[dict]:
    """Chinese lines in one frame. Box edges are fractions of the frame, size is the character size."""
    with Image.open(path) as img:
        width, height = img.size
        rgb = np.asarray(img.convert("RGB"))
    result = _engine()(str(path))
    lines = []
    for box, text, score in zip(result.boxes if result.boxes is not None else (), result.txts or (), result.scores or ()):
        han = _han(text)
        if score < _MIN_SCORE or not han:
            continue
        xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        lines.append(dict(text=text.strip(), han=han, score=float(score), size=min(w, h) / min(width, height),
                          x0=min(xs) / width, y0=min(ys) / height, x1=max(xs) / width, y1=max(ys) / height,
                          color=text_color(rgb, int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1)))
    return lines


def _same_row(a: dict, b: dict) -> bool:
    height = b["y1"] - b["y0"]
    return (abs((a["y0"] + a["y1"]) - (b["y0"] + b["y1"])) / 2 <= 0.6 * height
            and 0.6 <= (a["y1"] - a["y0"]) / max(height, 1e-6) <= 1.6)


def _distinct(texts: set[str]) -> int:
    """How many really different texts, so OCR misreads of one sign do not count as several."""
    kept: list[str] = []
    for text in sorted(texts):
        if all(SequenceMatcher(None, text, k, autojunk=False).ratio() < 0.7 for k in kept):
            kept.append(text)
    return len(kept)


def split_captions(frames: list[list[dict]], every: float, segments: list[Segment]):
    """Captions are the rows where several different lines repeat what is being said, or, said aloud or not
    (ASMR, music), where centred text keeps changing. A sign keeps its words."""
    said = [line for i, lines in enumerate(frames) for line in lines
            if len(line["han"]) >= 4 and _overlap(line["han"], _spoken(segments, i * every, 2)) >= 0.7]
    needed = max(1, min(3, len(segments)))
    rows: list[dict] = []
    for line in said:
        if any(_same_row(line, row) for row in rows):
            continue
        if len({other["han"] for other in said if _same_row(other, line)}) >= needed:
            rows.append(line)
    centred = [line for lines in frames for line in lines
               if len(line["han"]) >= 2 and line["size"] >= _READABLE and not _WATERMARK.search(line["text"])
               and abs((line["x0"] + line["x1"]) / 2 - 0.5) < 0.12]
    for line in centred:
        if any(_same_row(line, row) for row in rows):
            continue
        if _distinct({other["han"] for other in centred if _same_row(other, line)}) >= 3:
            rows.append(line)
    captions, rest = [], []
    for lines in frames:
        is_caption = [any(_same_row(line, row) for row in rows) for line in lines]
        captions.append([line for line, yes in zip(lines, is_caption) if yes])
        rest.append([line for line, yes in zip(lines, is_caption) if not yes])
    return captions, rest


def caption_boxes(captions: list[list[dict]], every: float) -> list[CaptionBox]:
    """One box per caption. Each reaches to the neighbouring samples, so no caption flashes before its blur."""
    if every > _EVERY_SEC and any(captions):
        # Captions change between sparse samples, so cover the widest one seen.
        every_line = [line for lines in captions for line in lines]
        x0, x1 = min(l["x0"] for l in every_line), max(l["x1"] for l in every_line)
        captions = [[{**line, "x0": x0, "x1": x1} for line in lines] for lines in captions]
    boxes: list[CaptionBox] = []
    for i, lines in enumerate(captions):
        start, end = max(0.0, (i - 1) * every), (i + 1) * every
        for line in lines:
            pad_y = 0.2 * (line["y1"] - line["y0"])
            x, y = max(0.0, line["x0"] - 0.015), max(0.0, line["y0"] - pad_y)
            box = CaptionBox(start_sec=start, end_sec=end, x_pct=round(x, 4), y_pct=round(y, 4),
                             w_pct=round(min(1.0, line["x1"] + 0.015) - x, 4),
                             h_pct=round(min(1.0, line["y1"] + pad_y) - y, 4), color=line.get("color", ""))
            same = next((b for b in reversed(boxes[-6:]) if b.end_sec >= i * every and all(
                abs(getattr(b, k) - getattr(box, k)) < 0.01 for k in ("x_pct", "y_pct", "w_pct", "h_pct"))), None)
            if same:
                same.end_sec = end
            else:
                boxes.append(box)
    return boxes


def caption_texts(captions: list[list[dict]], every: float, segments: list[Segment]) -> list[tuple[float, float, str]]:
    """(start, end, text) of each burned-in caption nobody says aloud. Flickers under a second are misreads."""
    tracks: list[dict] = []
    for i, lines in enumerate(captions):
        if not lines:
            continue
        text = " ".join(line["text"] for line in sorted(lines, key=lambda l: l["y0"]))
        score = min(line["score"] for line in lines)
        last = tracks[-1] if tracks else None
        if last and last["end"] >= i * every and SequenceMatcher(
                None, last["han"], _han(text), autojunk=False).ratio() >= 0.7:
            last["end"] = (i + 1) * every
            if score > last["score"]:
                last.update(text=text, han=_han(text), score=score)
        else:
            tracks.append(dict(start=i * every, end=(i + 1) * every, text=text, han=_han(text), score=score))
    return [(t["start"], t["end"], t["text"]) for t in tracks
            if t["end"] - t["start"] >= 1.0
            and _overlap(t["han"], _spoken(segments, (t["start"] + t["end"]) / 2, (t["end"] - t["start"]) / 2 + 1)) < 0.7]


def build_notes(frames: list[list[dict]], every: float, segments: list[Segment]) -> list[ScreenNote]:
    """One note per distinct text the video draws attention to."""
    tracks: list[dict] = []
    for i, lines in enumerate(frames):
        at = i * every
        for line in lines:
            if len(line["han"]) < 2 or line["size"] < _READABLE or _WATERMARK.search(line["text"]):
                continue
            track = next((t for t in tracks if SequenceMatcher(
                None, t["best"]["han"], line["han"], autojunk=False).ratio() >= 0.7), None)
            if track is None:
                tracks.append(dict(best=line, size=line["size"], start=at, end=at + every))
                continue
            if at <= track["end"] + every:  # later reappearances were already explained
                track["end"] = at + every
                track["size"] = max(track["size"], line["size"])
            if line["score"] > track["best"]["score"]:
                track["best"] = line

    chosen = []
    for track in tracks:
        best, held = track["best"], track["end"] - track["start"]
        talked_about = _overlap(best["han"], _spoken(segments, track["start"], 5)) >= 0.8
        if best["score"] >= _SURE_SCORE and (
            (track["size"] >= _BIG and held >= _HELD_SEC) or (talked_about and held >= _SPOKEN_HELD_SEC)
        ):
            chosen.append((talked_about, track))

    notes: list[ScreenNote] = []
    for _, track in sorted(chosen, key=lambda c: (c[0], c[1]["size"]), reverse=True):
        start = track["start"]
        end = start + min(_MAX_SEC, max(_MIN_SEC, track["end"] - start))
        if sum(n.start_sec < end and start < n.end_sec for n in notes) >= _MAX_AT_ONCE:
            continue
        top, bottom = track["best"]["y0"], track["best"]["y1"]
        covers = top < _TOP + _NOTE_BAND and bottom > _TOP
        notes.append(ScreenNote(start_sec=start, end_sec=end, zh_text=track["best"]["text"],
                                y_pct=round(min(0.5, bottom + 0.01) if covers else _TOP, 4)))
    return sorted(notes, key=lambda n: n.start_sec)


def scan_screen(
    video: Path, segments: list[Segment]
) -> tuple[list[CaptionBox], list[ScreenNote], list[tuple[float, float, str]]]:
    """Caption boxes to blur, notes for other text worth reading, and what the unspoken captions say."""
    # shortcut: past 4 minutes sampling gets sparser to bound OCR time, so brief signs can be missed.
    every = max(_EVERY_SEC, probe_media_duration(video) / _MAX_FRAMES)
    with tempfile.TemporaryDirectory(prefix="screen_") as tmp:
        frames = [read_frame(f) for f in sample_frames(video, Path(tmp), every)]
    captions, rest = split_captions(frames, every, segments)
    return caption_boxes(captions, every), build_notes(rest, every, segments), caption_texts(captions, every, segments)


def _slices(items):
    """(start, end, items visible throughout) between every change."""
    cuts = sorted({t for item in items for t in (item.start_sec, item.end_sec)})
    for start, end in zip(cuts, cuts[1:]):
        active = [item for item in items if item.start_sec <= start and item.end_sec >= end]
        if active:
            yield start, end, active


def caption_color(boxes: list[CaptionBox]) -> str:
    """The colour the original captions are mostly written in, weighted by time on screen; "" if unknown."""
    votes: dict[str, float] = {}
    for box in boxes:
        if box.color:
            votes[box.color] = votes.get(box.color, 0.0) + max(0.1, box.end_sec - box.start_sec)
    if not votes:
        return ""
    # Near colours (JPEG noise, antialiasing) vote together.
    def near(a: str, b: str) -> bool:
        return all(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) <= 40 for i in (1, 3, 5))
    return max(votes, key=lambda c: sum(w for other, w in votes.items() if near(c, other)))


def compose_blur_masks(boxes: list[CaptionBox], width: int, height: int, out_dir: Path) -> list[tuple[Path, float, float]]:
    """Full-frame masks, opaque where the original caption is at that moment and fading out softly around it."""
    masks = []
    scale = 8  # the mask is all soft edges, so a small one scales up without loss
    small = (max(1, width // scale), max(1, height // scale))
    soft = min(small) * _BLUR_SOFTNESS
    grow = 1.5 * soft  # keeps the caption itself fully covered, the fade happens outside it
    for i, (start, end, active) in enumerate(_slices(boxes)):
        alpha = Image.new("L", small, 0)
        draw = ImageDraw.Draw(alpha)
        for b in active:
            draw.rounded_rectangle(
                [b.x_pct * small[0] - grow, b.y_pct * small[1] - grow,
                 (b.x_pct + b.w_pct) * small[0] + grow, (b.y_pct + b.h_pct) * small[1] + grow],
                radius=2 * grow, fill=255)
        alpha = alpha.filter(ImageFilter.GaussianBlur(soft)).resize((width, height), Image.Resampling.BICUBIC)
        mask = Image.new("RGBA", (width, height), (255, 255, 255, 0))
        mask.putalpha(alpha)
        path = out_dir / f"blur_mask_{i:04d}.png"
        mask.save(path, compress_level=1)
        masks.append((path, start, end))
    return masks


def compose_note_strips(
    notes: list[ScreenNote], pngs: list[Path], width: int, height: int, out_dir: Path, strip_h: int | None = None
) -> list[tuple[Path, float, float]]:
    """Stack the notes visible in each time slice onto one strip, so FFmpeg needs a single overlay.
    strip_h: the strip's height when it is not the top of the picture (the top band of a 9:16 fill)."""
    strip_h = max(2, strip_h or int(height * _STRIP))
    gap = max(4, height // 160)
    image_of = {id(note): png for note, png in zip(notes, pngs, strict=True)}
    strips = []
    for i, (start, end, active) in enumerate(_slices(notes)):
        strip = Image.new("RGBA", (width, strip_h), (0, 0, 0, 0))
        below = 0
        for note in sorted(active, key=lambda n: n.y_pct):
            with Image.open(image_of[id(note)]) as src:
                img = src.convert("RGBA")
            top = note.y_pct * height - (img.height / 2 if note.kind == "caption" else 0)
            y = max(round(top), below, 0)
            if y + img.height > strip_h:
                continue  # never run into the main subtitle
            strip.paste(img, ((width - img.width) // 2, y), img)
            below = y + img.height + gap
        path = out_dir / f"note_strip_{i:04d}.png"
        strip.save(path)
        strips.append((path, start, end))
    return strips
