import json
import re
import time

import httpx

from backend.models import Segment
from backend.providers.ai.base import TranslationProvider
from backend.providers.ai.free_backups import translate_lines

_GOOGLE_GTX_URL = "https://translate.googleapis.com/translate_a/single"
_GOOGLE_MAX_CHUNK_CHARS = 3200
_GOOGLE_THROTTLE_SEC = 0.30
_GOOGLE_MAX_RETRIES = 3
_LLM_BATCH_SIZE = 30

# Film dialogue arrives cut into short lines ("那你为什么" / "会出现在这里"). A model that smooths the
# sentence moves words up a line and keeps the numbering, so every later subtitle shows one line
# early. The copied zh_text lets the parser catch that.
_LINE_RULE = (
    "Translate every segment on its own, even when a sentence continues on the next segment: "
    "never move words between segments, never merge or split them, and translate a fragment as a fragment. "
)

_LLM_SYSTEM_PROMPT = (
    "You are an expert Chinese-to-Thai video subtitle translator. "
    "Translate each numbered Chinese segment into accurate, natural, idiomatic Thai subtitles "
    "that preserve full meaning, tone, names, numbers, and culinary/cultural terms accurately. "
    "Use natural spoken Thai (not literal word-for-word translation), avoid trailing English periods '.', "
    "and keep each line clean and easy to read on screen. "
    "Every th_text must be written in Thai script: never copy, rephrase or explain the Chinese, "
    "and never answer in English or Chinese, nor mix English words into the Thai (write \"เข้าเนื้อ\", not \"เข้าflavor\"). "
    + _LINE_RULE
    + "Return ONLY a JSON array with strictly the same number of items in the same order, "
    'each shaped as {"index": <int>, "zh_text": "<that segment\'s Chinese, copied exactly>", '
    '"th_text": "<thai subtitle>"}.'
)


_LLM_ENGLISH_PROMPT = (
    "You are an expert Chinese-to-English subtitle translator for short films. "
    "Translate each numbered Chinese segment of film dialogue into natural, idiomatic spoken English subtitles "
    "that keep the full meaning, tone, emotion, names and numbers. "
    "Write the way people talk in a film, not a literal word-for-word translation, without a trailing period, "
    "and keep each line short and easy to read on screen. "
    "Every th_text must be English: never copy, rephrase or explain the Chinese. "
    + _LINE_RULE
    + "Return ONLY a JSON array with strictly the same number of items in the same order, "
    'each shaped as {"index": <int>, "zh_text": "<that segment\'s Chinese, copied exactly>", '
    '"th_text": "<english subtitle>"}.'
)


_LLM_VIETNAMESE_PROMPT = (
    "You are an expert Chinese-to-Vietnamese subtitle translator for short videos and films. "
    "Translate each numbered Chinese segment into natural, idiomatic spoken Vietnamese subtitles "
    "that keep the full meaning, tone, emotion, names and numbers, with the right forms of address "
    "(anh, em, chị, cô, ông, bà...) for who is speaking to whom. "
    "Write the way people talk, not a literal word-for-word translation, without a trailing period, "
    "and keep each line short and easy to read on screen. "
    "Every th_text must be Vietnamese with its diacritics: never copy, rephrase or explain the Chinese, "
    "and never answer in English or Chinese. "
    + _LINE_RULE
    + "Return ONLY a JSON array with strictly the same number of items in the same order, "
    'each shaped as {"index": <int>, "zh_text": "<that segment\'s Chinese, copied exactly>", '
    '"th_text": "<vietnamese subtitle>"}.'
)


def llm_prompt(lang: str = "th") -> str:
    """The system prompt for the subtitle language; the JSON key stays th_text for every language."""
    return {"en": _LLM_ENGLISH_PROMPT, "vi": _LLM_VIETNAMESE_PROMPT}.get(lang, _LLM_SYSTEM_PROMPT)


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


def _is_english_translation(seg: Segment) -> bool:
    if not _HAN.search(seg.zh_text):
        return True
    return bool(re.search(r"[A-Za-z]", seg.th_text)) and not _HAN.search(seg.th_text) and not _THAI.search(seg.th_text)


def is_translation(seg: Segment, lang: str = "th") -> bool:
    """Whether seg.th_text is a translation into lang of seg.zh_text. Vietnamese is checked like English:
    Latin letters, no Chinese or Thai left (a short Vietnamese line may carry no diacritic: "Anh ta")."""
    return _is_thai_translation(seg) if lang == "th" else _is_english_translation(seg)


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


_CONTEXT_LINES = 3


def llm_user_content(segments: list[Segment], context: list[Segment] | tuple = ()) -> str:
    """The segments to translate, after the lines just before them with their translations, so a sentence
    cut across two batches reads on (the Zestly extension sends its translator the last three lines too)."""
    payload = _build_llm_payload(segments)
    if not context:
        return payload
    earlier = json.dumps([{"zh_text": s.zh_text, "th_text": s.th_text} for s in context], ensure_ascii=False)
    return (
        "Lines just before these, already translated, for context only: do not translate or return them.\n"
        f"{earlier}\n\nSegments:\n{payload}"
    )


_NOT_TEXT = re.compile(r"[\s\W_]+", re.UNICODE)


def _same_line(echo: str, original: str) -> bool:
    """Whether the Chinese a model copied back is this segment's own line, allowing for
    dropped punctuation and a slip of a character or two."""
    from backend.providers.ai.asr import to_simplified_chinese

    a, b = (_NOT_TEXT.sub("", to_simplified_chinese(text)) for text in (echo, original))
    if a == b or not a or not b:  # an empty copy says nothing either way
        return True
    from difflib import SequenceMatcher

    return SequenceMatcher(None, a, b).ratio() >= 0.75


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

    source = {seg.index: seg.zh_text for seg in segments}
    by_index: dict[int, str] = {}
    for item in parsed:
        if isinstance(item, dict) and "index" in item and "th_text" in item:
            try:
                index = int(item["index"])
            except (TypeError, ValueError):
                continue
            echo = item.get("zh_text")
            if isinstance(echo, str) and index in source and not _same_line(echo, source[index]):
                by_index[index] = ""  # this line's words came from another line: ask again alone
            else:
                by_index[index] = str(item["th_text"]).strip()

    if len(parsed) != len(segments):
        # A model that drops or merges a line still numbers the rest: keep those, and leave the
        # missing ones empty so the caller asks for them again on their own.
        if not any(seg.index in by_index for seg in segments):
            raise ValueError(
                f"LLM translator returned segment count {len(parsed)}, expected {len(segments)}"
            )
        return [seg.model_copy(update={"th_text": by_index.get(seg.index, "")}) for seg in segments]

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


def _translate_chunk_text(text: str, sleep_fn=time.sleep, lang: str = "th") -> str:
    last_exc: Exception | None = None
    for attempt in range(_GOOGLE_MAX_RETRIES):
        try:
            return _translate_via_gtx(text) if lang == "th" else _translate_via_gtx(text, target=lang)
        except Exception as exc:
            last_exc = exc
            if attempt < _GOOGLE_MAX_RETRIES - 1:
                sleep_fn(1.0 * (2**attempt))

    # Fallback to deep-translator if gtx endpoint failed
    try:
        from deep_translator import GoogleTranslator

        return (GoogleTranslator(source="zh-CN", target=lang).translate(text) or "").strip()
    except Exception:
        assert last_exc is not None
        raise last_exc


class FreeGoogleTranslator(TranslationProvider):
    """Google Translate, then Microsoft, Yandex and MyMemory in turn when Google refuses (no key needed)."""

    def __init__(self, lang: str = "th") -> None:
        self.lang = lang

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        try:
            return self._google(segments)
        except Exception as google_failed:
            todo = [i for i, seg in enumerate(segments) if seg.zh_text.strip()]
            try:
                answers = translate_lines([re.sub(r"\s+", " ", segments[i].zh_text).strip() for i in todo], self.lang)
            except Exception:
                raise google_failed from None
            by_pos = dict(zip(todo, answers, strict=True))
            return [seg.model_copy(update={"th_text": by_pos.get(i, "")}) for i, seg in enumerate(segments)]

    def _google(self, segments: list[Segment]) -> list[Segment]:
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
                results[i] = _translate_chunk_text(cleaned[i], lang=self.lang)
                continue

            joined = "\n".join(cleaned[i] for i in indices)
            batch_out = _translate_chunk_text(joined, lang=self.lang)
            lines = [line.strip() for line in batch_out.splitlines()]
            if len(lines) == len(indices):
                for i, th in zip(indices, lines, strict=True):
                    results[i] = th
            else:
                # Fallback to throttled per-segment calls if line breaks shifted
                for pos, i in enumerate(indices):
                    if pos > 0:
                        time.sleep(_GOOGLE_THROTTLE_SEC)
                    results[i] = _translate_chunk_text(cleaned[i], lang=self.lang)

        return [
            seg.model_copy(update={"th_text": th})
            for seg, th in zip(segments, results, strict=True)
        ]


def _translate_in_llm_batches(
    segments: list[Segment],
    call_batch,
    batch_size: int = _LLM_BATCH_SIZE,
    lang: str = "th",
    with_context: bool = False,
) -> list[Segment]:
    """Translate long segment lists in fixed-size batches so 30-60 min videos never hit output token limits.

    with_context: call_batch(batch, context) gets the last _CONTEXT_LINES translated lines before the batch."""
    results: list[Segment] = []
    for start in range(0, len(segments), batch_size):
        batch = segments[start : start + batch_size]
        last_exc: Exception | None = None
        for _attempt in range(2):
            try:
                raw_text = call_batch(batch, results[-_CONTEXT_LINES:]) if with_context else call_batch(batch)
                results.extend(_parse_llm_translations(raw_text, batch))
                last_exc = None
                break
            except ValueError as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
    return _retranslate_untranslated(results, call_batch, lang)


def _retranslate_untranslated(results: list[Segment], call_batch, lang: str = "th") -> list[Segment]:
    """Small local models answer some lines in Chinese or English, or slip an English word into Thai
    ("ผัดให้เข้าflavor"). Ask once more for those alone, then Google Translate. A line that is still not
    in the target language is left empty, so no Chinese reaches the video; Thai with a stray English
    word is kept."""
    def ok(seg: Segment) -> bool:
        if not seg.th_text.strip():
            return not seg.zh_text.strip()  # a line the model dropped
        return is_translation(seg, lang)

    bad = [seg for seg in results if not ok(seg)]
    if not bad:
        return results
    fixed: dict[int, Segment] = {}
    try:
        fixed = {s.index: s for s in _parse_llm_translations(call_batch(bad), bad) if ok(s)}
    except Exception:
        pass
    still = [seg for seg in bad if seg.index not in fixed]
    if still:
        try:
            fixed.update((s.index, s) for s in FreeGoogleTranslator(lang).translate_segments(still) if ok(s))
        except Exception:
            pass
    keep = (lambda seg: False) if lang == "en" else _readable_thai

    def last_resort(seg: Segment) -> Segment:
        if keep(seg):
            return seg
        # nothing to translate (a number, a Latin name): show it as it is rather than nothing
        return seg.model_copy(update={"th_text": "" if _HAN.search(seg.zh_text) else seg.zh_text.strip()})

    return [seg if ok(seg) else fixed.get(seg.index, last_resort(seg)) for seg in results]


class GeminiTranslator(TranslationProvider):
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash", lang: str = "th") -> None:
        self.lang = lang
        self.api_key = api_key
        self.model = model

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        from google import genai

        client = genai.Client(api_key=self.api_key)

        def _call(batch: list[Segment], context: list[Segment] | tuple = ()) -> str:
            body = llm_user_content(batch, context)
            prompt = f"{llm_prompt(self.lang)}\n\n" + (body if context else f"Segments:\n{body}")
            response = client.models.generate_content(model=self.model, contents=prompt)
            return response.text or ""

        return _translate_in_llm_batches(segments, _call, lang=self.lang, with_context=True)


class OpenAITranslator(TranslationProvider):
    def __init__(self, api_key: str, model: str = "gpt-4o-mini", lang: str = "th") -> None:
        self.lang = lang
        self.api_key = api_key
        self.model = model

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key)

        def _call(batch: list[Segment], context: list[Segment] | tuple = ()) -> str:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": llm_prompt(self.lang)},
                    {"role": "user", "content": llm_user_content(batch, context)},
                ],
            )
            return response.choices[0].message.content or ""

        return _translate_in_llm_batches(segments, _call, lang=self.lang, with_context=True)


class OllamaTranslator(TranslationProvider):
    """Offline Chinese -> Thai translation via local Ollama (Qwen2.5 / Hunyuan-MT GGUF) on Windows & macOS."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:7b",
        timeout: float = 120.0,
        lang: str = "th",
    ) -> None:
        self.lang = lang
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
                            {"role": "system", "content": llm_prompt(self.lang)},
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

        return _translate_in_llm_batches(segments, _call, batch_size=20, lang=self.lang)
