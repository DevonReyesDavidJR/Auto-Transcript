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
