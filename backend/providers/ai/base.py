from abc import ABC, abstractmethod
from pathlib import Path

from backend.models import Segment


class ProviderConfigError(ValueError):
    """Raised when a configured AI provider is unknown or missing a required API key."""


class ASRProvider(ABC):
    @abstractmethod
    def transcribe(self, audio_path: Path) -> list[Segment]:
        """Transcribe speech from audio_path into timed Chinese segments."""


class TranslationProvider(ABC):
    @abstractmethod
    def translate_segments(self, segments: list[Segment]) -> list[Segment]:
        """Translate Chinese segment text into Thai while preserving timing and count."""

    def shorten(self, segment: Segment, attempt: int, limit: float) -> str:
        """Return a shorter Thai line fitting within `limit` base chars (default: unchanged)."""
        return segment.th_text


class TTSProvider(ABC):
    @abstractmethod
    def synthesize(
        self, text: str, output_path: Path, voice: str | None = None
    ) -> Path:
        """Synthesize Thai speech for text to output_path and return the saved path."""
