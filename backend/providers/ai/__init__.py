from backend.models import AppSettings
from backend.providers.ai.asr import FasterWhisperASR, OpenAIWhisperASR
from backend.providers.ai.base import (
    ASRProvider,
    ProviderConfigError,
    TranslationProvider,
    TTSProvider,
)
from backend.providers.ai.local import KanyaTTS, LocalTranslator
from backend.providers.ai.translate import (
    FreeGoogleTranslator,
    GeminiTranslator,
    OpenAITranslator,
)
from backend.providers.ai.tts import (
    EdgeTTSProvider,
    ElevenLabsTTSProvider,
    OpenAITTSProvider,
)


def _require_key(key: str, provider_label: str) -> str:
    cleaned = key.strip()
    if not cleaned:
        raise ProviderConfigError(
            f"{provider_label} API key is required when using {provider_label}."
        )
    return cleaned


def _validate_asr(settings: AppSettings) -> None:
    if settings.asr_provider == "faster_whisper":
        return
    if settings.asr_provider == "openai":
        _require_key(settings.openai_api_key, "OpenAI")
        return
    raise ProviderConfigError(f"Unsupported ASR provider: {settings.asr_provider}")


def _validate_translation(settings: AppSettings) -> None:
    if settings.translation_provider in ("local", "google_free"):
        return
    if settings.translation_provider == "gemini":
        _require_key(settings.gemini_api_key, "Gemini")
        return
    if settings.translation_provider == "openai":
        _require_key(settings.openai_api_key, "OpenAI")
        return
    raise ProviderConfigError(
        f"Unsupported translation provider: {settings.translation_provider}"
    )


def _validate_tts(settings: AppSettings) -> None:
    if settings.tts_provider in ("local", "edge_tts"):
        return
    if settings.tts_provider == "elevenlabs":
        _require_key(settings.elevenlabs_api_key, "ElevenLabs")
        return
    if settings.tts_provider == "openai":
        _require_key(settings.openai_api_key, "OpenAI")
        return
    raise ProviderConfigError(f"Unsupported TTS provider: {settings.tts_provider}")


def validate_provider_settings(settings: AppSettings) -> None:
    _validate_asr(settings)
    _validate_translation(settings)
    _validate_tts(settings)


def get_asr_provider(settings: AppSettings) -> ASRProvider:
    _validate_asr(settings)
    if settings.asr_provider == "faster_whisper":
        return FasterWhisperASR(model_size=settings.whisper_model)
    return OpenAIWhisperASR(api_key=settings.openai_api_key.strip())


def get_translation_provider(settings: AppSettings) -> TranslationProvider:
    _validate_translation(settings)
    if settings.translation_provider == "local":
        return LocalTranslator()
    if settings.translation_provider == "google_free":
        return FreeGoogleTranslator()
    if settings.translation_provider == "gemini":
        return GeminiTranslator(api_key=settings.gemini_api_key.strip())
    return OpenAITranslator(api_key=settings.openai_api_key.strip())


def get_tts_provider(settings: AppSettings) -> TTSProvider:
    _validate_tts(settings)
    if settings.tts_provider == "local":
        return KanyaTTS(default_voice=settings.tts_voice)
    if settings.tts_provider == "edge_tts":
        return EdgeTTSProvider(default_voice=settings.tts_voice)
    if settings.tts_provider == "elevenlabs":
        return ElevenLabsTTSProvider(
            api_key=settings.elevenlabs_api_key.strip(),
            voice_id=settings.elevenlabs_voice_id,
        )
    return OpenAITTSProvider(
        api_key=settings.openai_api_key.strip(),
        default_voice=settings.tts_voice,
    )


__all__ = [
    "ASRProvider",
    "EdgeTTSProvider",
    "ElevenLabsTTSProvider",
    "FasterWhisperASR",
    "FreeGoogleTranslator",
    "GeminiTranslator",
    "OpenAITTSProvider",
    "OpenAITranslator",
    "OpenAIWhisperASR",
    "ProviderConfigError",
    "TTSProvider",
    "TranslationProvider",
    "get_asr_provider",
    "get_translation_provider",
    "get_tts_provider",
    "validate_provider_settings",
]
