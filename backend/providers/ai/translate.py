import json
import re

from backend.models import Segment
from backend.providers.ai.base import TranslationProvider

_LLM_SYSTEM_PROMPT = (
    "You are a Thai dubbing translator for short-form videos. "
    "Translate each numbered Chinese segment into concise, natural conversational Thai "
    "whose spoken length fits the segment's duration_sec in seconds. "
    "Return ONLY a JSON array with strictly the same number of items in the same order, "
    'each shaped as {"index": <int>, "th_text": "<thai translation>"}.'
)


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


class FreeGoogleTranslator(TranslationProvider):
    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        from deep_translator import GoogleTranslator

        translator = GoogleTranslator(source="zh-CN", target="th")
        translated: list[Segment] = []
        for seg in segments:
            text = seg.zh_text.strip()
            th_text = (translator.translate(text) or "").strip() if text else ""
            translated.append(seg.model_copy(update={"th_text": th_text}))
        return translated


class GeminiTranslator(TranslationProvider):
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self.api_key = api_key
        self.model = model

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        from google import genai

        client = genai.Client(api_key=self.api_key)
        prompt = f"{_LLM_SYSTEM_PROMPT}\n\nSegments:\n{_build_llm_payload(segments)}"
        response = client.models.generate_content(model=self.model, contents=prompt)
        return _parse_llm_translations(response.text or "", segments)


class OpenAITranslator(TranslationProvider):
    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        self.api_key = api_key
        self.model = model

    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        if not segments:
            return []
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key)
        response = client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": _LLM_SYSTEM_PROMPT},
                {"role": "user", "content": _build_llm_payload(segments)},
            ],
        )
        content = response.choices[0].message.content or ""
        return _parse_llm_translations(content, segments)
