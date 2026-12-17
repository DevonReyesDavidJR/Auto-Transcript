import json
import re
import time

import httpx

from backend.models import Segment
from backend.providers.ai.base import TranslationProvider

_GOOGLE_GTX_URL = "https://translate.googleapis.com/translate_a/single"
_GOOGLE_MAX_CHUNK_CHARS = 3200
_GOOGLE_THROTTLE_SEC = 0.30
_GOOGLE_MAX_RETRIES = 3
_LLM_BATCH_SIZE = 60

_LLM_SYSTEM_PROMPT = (
    "You are an expert Chinese-to-Thai video subtitle translator. "
    "Translate each numbered Chinese segment into accurate, natural, idiomatic Thai subtitles "
    "that preserve full meaning, tone, names, numbers, and culinary/cultural terms accurately. "
    "Use natural spoken Thai (not literal word-for-word translation), avoid trailing English periods '.', "
    "and keep each line clean and easy to read on screen. "
    "Every th_text must be written in Thai script: never copy, rephrase or explain the Chinese, "
    "and never answer in English or Chinese, nor mix English words into the Thai (write \"เข้าเนื้อ\", not \"เข้าflavor\"). "
    "Return ONLY a JSON array with strictly the same number of items in the same order, "
    'each shaped as {"index": <int>, "th_text": "<thai subtitle>"}.'
)


_THAI = re.compile(r"[\u0E00-\u0E7F]")
_HAN = re.compile(r"[\u4E00-\u9FFF]")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
_UNITS = {"ml", "kg", "mg", "cm", "mm", "ok"}


def _readable_thai(seg: Segment) -> bool:
    return bool(_THAI.search(seg.th_text)) and not _HAN.search(seg.th_text)


def _is_thai_translation(seg: Segment) -> bool:
    """Chinese in, Thai out: a line still in Chinese or in English, even one English word, is not a
    translation. Latin words the source itself has (brands, "KFC") and units may stay."""
    if not _HAN.search(seg.zh_text):
        return True  # numbers, names in Latin script: nothing to translate
    if not _readable_thai(seg):
        return False
    source = seg.zh_text.lower()
    return all(w.lower() in _UNITS or w.lower() in source for w in _LATIN_WORD.findall(seg.th_text))


def _build_llm_payload(segments: list[Segment]) -> str:
    items = [
        {
            "index": seg.index,
            "duration_sec": round(max(0.0, seg.end_sec - seg.start_sec), 2),
            "zh_text": seg.zh_text,
        }
        for seg in segments
    ]
    return json.dumps(items, ensure_ascii=False)


def _parse_llm_translations(raw_text: str, segments: list[Segment]) -> list[Segment]:
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(.*?)```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM translator returned invalid JSON: {exc}") from exc

    if isinstance(parsed, dict) and isinstance(parsed.get("segments"), list):
        parsed = parsed["segments"]

    if not isinstance(parsed, list):
        raise ValueError("LLM translator response must be a JSON array of segments")

    if len(parsed) != len(segments):
        raise ValueError(
            f"LLM translator returned segment count {len(parsed)}, expected {len(segments)}"
        )

    by_index: dict[int, str] = {}
    for item in parsed:
        if isinstance(item, dict) and "index" in item and "th_text" in item:
            by_index[int(item["index"])] = str(item["th_text"]).strip()

    translated: list[Segment] = []
    for seg, item in zip(segments, parsed, strict=True):
        if seg.index in by_index:
            th_text = by_index[seg.index]
        elif isinstance(item, dict) and "th_text" in item:
            th_text = str(item["th_text"]).strip()
        else:
            raise ValueError("LLM translator item missing 'th_text'")
        translated.append(seg.model_copy(update={"th_text": th_text}))
    return translated


def _translate_via_gtx(text: str, timeout: float = 20.0, source: str = "zh-CN", target: str = "th") -> str:
    resp = httpx.post(
        _GOOGLE_GTX_URL,
        params={"client": "gtx", "sl": source, "tl": target, "dt": "t"},
        data={"q": text},
        timeout=timeout,
    )
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
        raise ValueError("Unexpected response from Google Translate gtx endpoint")
    return "".join(str(part[0]) for part in payload[0] if isinstance(part, list) and part and part[0]).strip()


def _translate_chunk_text(text: str, sleep_fn=time.sleep) -> str:
    last_exc: Exception | None = None
    for attempt in range(_GOOGLE_MAX_RETRIES):
        try:
            return _translate_via_gtx(text)
        except Exception as exc:
            last_exc = exc
            if attempt < _GOOGLE_MAX_RETRIES - 1:
                sleep_fn(1.0 * (2**attempt))

    # Fallback to deep-translator if gtx endpoint failed
    try:
        from deep_translator import GoogleTranslator

        return (GoogleTranslator(source="zh-CN", target="th").translate(text) or "").strip()
    except Exception:
        assert last_exc is not None
        raise last_exc


class FreeGoogleTranslator(TranslationProvider):
    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []

        cleaned = [re.sub(r"\s+", " ", seg.zh_text).strip() for seg in segments]
        results = [""] * len(segments)

        # Group non-empty indices into chunks under Google Translate's char limit
        chunks: list[list[int]] = []
        current: list[int] = []
        current_len = 0
        for idx, text in enumerate(cleaned):
            if not text:
                continue
            added_len = len(text) + (1 if current else 0)
            if current and current_len + added_len > _GOOGLE_MAX_CHUNK_CHARS:
                chunks.append(current)
                current = [idx]
                current_len = len(text)
            else:
                current.append(idx)
                current_len += added_len
        if current:
            chunks.append(current)

        for chunk_idx, indices in enumerate(chunks):
            if chunk_idx > 0:
                time.sleep(_GOOGLE_THROTTLE_SEC)
            if len(indices) == 1:
                i = indices[0]
                results[i] = _translate_chunk_text(cleaned[i])
                continue

            joined = "\n".join(cleaned[i] for i in indices)
            batch_out = _translate_chunk_text(joined)
            lines = [line.strip() for line in batch_out.splitlines()]
            if len(lines) == len(indices):
                for i, th in zip(indices, lines, strict=True):
                    results[i] = th
            else:
                # Fallback to throttled per-segment calls if line breaks shifted
                for pos, i in enumerate(indices):
                    if pos > 0:
                        time.sleep(_GOOGLE_THROTTLE_SEC)
                    results[i] = _translate_chunk_text(cleaned[i])

        return [
            seg.model_copy(update={"th_text": th})
            for seg, th in zip(segments, results, strict=True)
        ]


def _translate_in_llm_batches(
    segments: list[Segment],
    call_batch,
    batch_size: int = _LLM_BATCH_SIZE,
) -> list[Segment]:
    """Translate long segment lists in fixed-size batches so 30-60 min videos never hit output token limits."""
    results: list[Segment] = []
    for start in range(0, len(segments), batch_size):
        batch = segments[start : start + batch_size]
        last_exc: Exception | None = None
        for _attempt in range(2):
            try:
                raw_text = call_batch(batch)
                results.extend(_parse_llm_translations(raw_text, batch))
                last_exc = None
                break
            except ValueError as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
    return _retranslate_untranslated(results, call_batch)


def _retranslate_untranslated(results: list[Segment], call_batch) -> list[Segment]:
    """Small local models answer some lines in Chinese or English, or slip an English word into Thai
    ("ผัดให้เข้าflavor"). Ask once more for those alone, then Google Translate. A line that is still not
    Thai is left empty, so no Chinese reaches the video; Thai with a stray English word is kept."""
    bad = [seg for seg in results if not _is_thai_translation(seg)]
    if not bad:
        return results
    fixed: dict[int, Segment] = {}
    try:
        fixed = {s.index: s for s in _parse_llm_translations(call_batch(bad), bad) if _is_thai_translation(s)}
    except Exception:
        pass
    still = [seg for seg in bad if seg.index not in fixed]
    if still:
        try:
            fixed.update((s.index, s) for s in FreeGoogleTranslator().translate_segments(still) if _is_thai_translation(s))
        except Exception:
            pass
    return [
        seg if _is_thai_translation(seg) else fixed.get(
            seg.index, seg if _readable_thai(seg) else seg.model_copy(update={"th_text": ""}))
        for seg in results
    ]


class GeminiTranslator(TranslationProvider):
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self.api_key = api_key
        self.model = model

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        from google import genai

        client = genai.Client(api_key=self.api_key)

        def _call(batch: list[Segment]) -> str:
            prompt = f"{_LLM_SYSTEM_PROMPT}\n\nSegments:\n{_build_llm_payload(batch)}"
            response = client.models.generate_content(model=self.model, contents=prompt)
            return response.text or ""

        return _translate_in_llm_batches(segments, _call)


class OpenAITranslator(TranslationProvider):
    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        self.api_key = api_key
        self.model = model

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key)

        def _call(batch: list[Segment]) -> str:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": _LLM_SYSTEM_PROMPT},
                    {"role": "user", "content": _build_llm_payload(batch)},
                ],
            )
            return response.choices[0].message.content or ""

        return _translate_in_llm_batches(segments, _call)


class OllamaTranslator(TranslationProvider):
    """Offline Chinese -> Thai translation via local Ollama (Qwen2.5 / Hunyuan-MT GGUF) on Windows & macOS."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:7b",
        timeout: float = 120.0,
    ) -> None:
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.model = (model or "qwen2.5:7b").strip()
        self.timeout = timeout

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []

        def _call(batch: list[Segment]) -> str:
            try:
                resp = httpx.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": self.model,
                        "stream": False,
                        "options": {"temperature": 0.1},
                        "messages": [
                            {"role": "system", "content": _LLM_SYSTEM_PROMPT},
                            {"role": "user", "content": _build_llm_payload(batch)},
                        ],
                    },
                    timeout=self.timeout,
                )
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                raise RuntimeError(
                    f"Không kết nối được Ollama ({self.base_url}, model {self.model}). "
                    f"Hãy mở Ollama và chạy: ollama pull {self.model}"
                ) from exc
            data = resp.json()
            message = data.get("message") if isinstance(data, dict) else None
            return str((message or {}).get("content") or "")

        return _translate_in_llm_batches(segments, _call, batch_size=20)
