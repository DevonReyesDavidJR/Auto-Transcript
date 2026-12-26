from backend.models import AppSettings
from backend.providers.ai.asr import (
    FasterWhisperASR,
    FunASRParaformer,
    OpenAIWhisperASR,
    SherpaParaformerASR,
    SherpaSenseVoiceASR,
)
from backend.providers.ai.base import (
    ASRProvider,
    ProviderConfigError,
    TranslationProvider,
)
from backend.providers.ai.local import LocalTranslator
from backend.providers.ai.translate import (
    FreeGoogleTranslator,
    GeminiTranslator,
    OllamaTranslator,
    OpenAITranslator,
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
    if settings.translation_provider in ("local", "google_free", "ollama"):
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


def validate_provider_settings(settings: AppSettings) -> None:
    _validate_asr(settings)
    _validate_translation(settings)


def get_asr_provider(settings: AppSettings) -> ASRProvider:
    _validate_asr(settings)
    if settings.asr_provider == "faster_whisper":
        if settings.whisper_model == "paraformer-zh":
            return SherpaParaformerASR()
        if settings.whisper_model == "paraformer-funasr":
            return FunASRParaformer()
        if settings.whisper_model == "sensevoice-onnx":
            return SherpaSenseVoiceASR()
        return FasterWhisperASR(model_size=settings.whisper_model)
    return OpenAIWhisperASR(api_key=settings.openai_api_key.strip())


def get_translation_provider(settings: AppSettings, lang: str = "th") -> TranslationProvider:
    """The translator the settings pick, aimed at lang: "th" for Thai, "en" for Phim's English."""
    _validate_translation(settings)
    if settings.translation_provider == "local":
        return LocalTranslator(lang=lang)
    if settings.translation_provider == "google_free":
        return FreeGoogleTranslator(lang=lang)
    if settings.translation_provider == "ollama":
        return OllamaTranslator(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            lang=lang,
        )
    if settings.translation_provider == "gemini":
        return GeminiTranslator(api_key=settings.gemini_api_key.strip(), lang=lang)
    return OpenAITranslator(api_key=settings.openai_api_key.strip(), lang=lang)


__all__ = [
    "ASRProvider",
    "FasterWhisperASR",
    "FreeGoogleTranslator",
    "FunASRParaformer",
    "GeminiTranslator",
    "LocalTranslator",
    "OllamaTranslator",
    "OpenAITranslator",
    "OpenAIWhisperASR",
    "ProviderConfigError",
    "SherpaParaformerASR",
    "SherpaSenseVoiceASR",
    "TranslationProvider",
    "get_asr_provider",
    "get_translation_provider",
    "validate_provider_settings",
]
