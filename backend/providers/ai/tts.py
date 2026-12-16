import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile

import httpx

from backend.providers.ai.base import TTSProvider
from backend.providers.ai.local import encode_trimmed

DEFAULT_EDGE_VOICE = "th-TH-PremwadeeNeural"
DEFAULT_ELEVENLABS_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"
DEFAULT_OPENAI_VOICE = "alloy"
OPENAI_VOICES = frozenset(
    {"alloy", "ash", "coral", "echo", "fable", "onyx", "nova", "sage", "shimmer"}
)


def _run_coro(coro) -> None:
    """Run an async coroutine safely whether or not an event loop is already active."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(coro)
        return
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, coro).result()


class EdgeTTSProvider(TTSProvider):
    def __init__(self, default_voice: str = DEFAULT_EDGE_VOICE) -> None:
        self.default_voice = default_voice or DEFAULT_EDGE_VOICE

    def synthesize(
        self, text: str, output_path: Path, voice: str | None = None
    ) -> Path:
        import edge_tts

        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        selected_voice = voice or self.default_voice
        communicate = edge_tts.Communicate(text, voice=selected_voice)
        # A dropped connection must not leave a partial clip that later renders would reuse.
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            speech, encoded = Path(tmp) / "voice.mp3", Path(tmp) / "trimmed.mp3"
            _run_coro(communicate.save(str(speech)))
            encode_trimmed(speech, encoded)
            encoded.replace(dest)
        return dest


class ElevenLabsTTSProvider(TTSProvider):
    def __init__(
        self,
        api_key: str,
        voice_id: str = "",
        model_id: str = "eleven_multilingual_v2",
        timeout: float = 60.0,
    ) -> None:
        self.api_key = api_key
        self.voice_id = voice_id.strip() or DEFAULT_ELEVENLABS_VOICE_ID
        self.model_id = model_id
        self.timeout = timeout

    def synthesize(
        self, text: str, output_path: Path, voice: str | None = None
    ) -> Path:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        selected_voice = (voice or self.voice_id).strip()
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{selected_voice}"
        response = httpx.post(
            url,
            headers={
                "xi-api-key": self.api_key,
                "Accept": "audio/mpeg",
                "Content-Type": "application/json",
            },
            json={"text": text, "model_id": self.model_id},
            timeout=self.timeout,
        )
        response.raise_for_status()
        dest.write_bytes(response.content)
        return dest


class OpenAITTSProvider(TTSProvider):
    def __init__(
        self,
        api_key: str,
        default_voice: str = DEFAULT_OPENAI_VOICE,
        model: str = "tts-1",
    ) -> None:
        self.api_key = api_key
        self.default_voice = (
            default_voice if default_voice in OPENAI_VOICES else DEFAULT_OPENAI_VOICE
        )
        self.model = model

    def synthesize(
        self, text: str, output_path: Path, voice: str | None = None
    ) -> Path:
        from openai import OpenAI

        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        selected_voice = (
            voice if voice in OPENAI_VOICES else self.default_voice
        )
        client = OpenAI(api_key=self.api_key)
        response = client.audio.speech.create(
            model=self.model,
            voice=selected_voice,
            input=text,
        )
        dest.write_bytes(response.content)
        return dest
