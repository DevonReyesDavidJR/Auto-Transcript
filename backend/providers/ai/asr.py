from pathlib import Path
from typing import Any

from backend.models import Segment
from backend.providers.ai.base import ASRProvider


def _extract_segment_fields(raw: Any) -> tuple[float, float, str]:
    if isinstance(raw, dict):
        return float(raw["start"]), float(raw["end"]), str(raw.get("text", "")).strip()
    return (
        float(getattr(raw, "start", 0.0)),
        float(getattr(raw, "end", 0.0)),
        str(getattr(raw, "text", "")).strip(),
    )


class FasterWhisperASR(ASRProvider):
    def __init__(
        self,
        model_size: str = "medium",
        device: str = "auto",
        compute_type: str = "int8",
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
        return self._model

    def transcribe(self, audio_path: Path) -> list[Segment]:
        model = self._get_model()
        raw_segments, _info = model.transcribe(
            str(audio_path), language="zh", vad_filter=True
        )
        segments: list[Segment] = []
        for raw in raw_segments:
            start_sec, end_sec, text = _extract_segment_fields(raw)
            if not text:
                continue
            segments.append(
                Segment(
                    index=len(segments),
                    start_sec=start_sec,
                    end_sec=end_sec,
                    zh_text=text,
                )
            )
        return segments


class OpenAIWhisperASR(ASRProvider):
    def __init__(self, api_key: str, model: str = "whisper-1") -> None:
        self.api_key = api_key
        self.model = model

    def transcribe(self, audio_path: Path) -> list[Segment]:
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key)
        with Path(audio_path).open("rb") as audio_file:
            response = client.audio.transcriptions.create(
                model=self.model,
                file=audio_file,
                language="zh",
                response_format="verbose_json",
            )

        raw_segments = getattr(response, "segments", None) or []
        segments: list[Segment] = []
        for raw in raw_segments:
            start_sec, end_sec, text = _extract_segment_fields(raw)
            if not text:
                continue
            segments.append(
                Segment(
                    index=len(segments),
                    start_sec=start_sec,
                    end_sec=end_sec,
                    zh_text=text,
                )
            )
        return segments
