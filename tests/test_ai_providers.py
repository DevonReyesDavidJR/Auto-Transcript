from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.models import AppSettings, Segment
from backend.providers.ai import (
    get_asr_provider,
    get_translation_provider,
    get_tts_provider,
    validate_provider_settings,
)
from backend.providers.ai.asr import FasterWhisperASR, OpenAIWhisperASR
from backend.providers.ai.local import KanyaTTS, LocalTranslator
from backend.providers.ai.base import ProviderConfigError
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


def test_default_settings_resolve_to_local_providers_with_no_keys():
    settings = AppSettings()
    validate_provider_settings(settings)
    assert isinstance(get_asr_provider(settings), FasterWhisperASR)
    assert isinstance(get_translation_provider(settings), LocalTranslator)
    assert isinstance(get_tts_provider(settings), KanyaTTS)


def test_paid_provider_without_key_fails_fast():
    settings = AppSettings(tts_provider="elevenlabs", elevenlabs_api_key="")
    with pytest.raises(ProviderConfigError, match="ElevenLabs"):
        validate_provider_settings(settings)

    settings_oai = AppSettings(translation_provider="openai", openai_api_key="")
    with pytest.raises(ProviderConfigError, match="OpenAI"):
        validate_provider_settings(settings_oai)

    settings_gemini = AppSettings(translation_provider="gemini", gemini_api_key="   ")
    with pytest.raises(ProviderConfigError, match="Gemini"):
        validate_provider_settings(settings_gemini)

    settings_asr = AppSettings(asr_provider="openai", openai_api_key="")
    with pytest.raises(ProviderConfigError, match="OpenAI"):
        get_asr_provider(settings_asr)

    settings_tts = AppSettings(tts_provider="openai", openai_api_key="")
    with pytest.raises(ProviderConfigError, match="OpenAI"):
        get_tts_provider(settings_tts)


def test_unknown_provider_raises_config_error():
    with pytest.raises(ProviderConfigError, match="ASR"):
        validate_provider_settings(AppSettings(asr_provider="unknown"))
    with pytest.raises(ProviderConfigError, match="translation"):
        validate_provider_settings(AppSettings(translation_provider="unknown"))
    with pytest.raises(ProviderConfigError, match="TTS"):
        validate_provider_settings(AppSettings(tts_provider="unknown"))


def test_paid_providers_resolve_when_keys_present():
    settings = AppSettings(
        asr_provider="openai",
        translation_provider="gemini",
        tts_provider="elevenlabs",
        openai_api_key="sk-test",
        gemini_api_key="gm-test",
        elevenlabs_api_key="el-test",
        elevenlabs_voice_id="voice-123",
    )
    validate_provider_settings(settings)
    assert isinstance(get_asr_provider(settings), OpenAIWhisperASR)
    assert isinstance(get_translation_provider(settings), GeminiTranslator)
    assert isinstance(get_tts_provider(settings), ElevenLabsTTSProvider)

    oai_settings = AppSettings(
        translation_provider="openai",
        tts_provider="openai",
        openai_api_key="sk-test",
    )
    validate_provider_settings(oai_settings)
    assert isinstance(get_translation_provider(oai_settings), OpenAITranslator)
    assert isinstance(get_tts_provider(oai_settings), OpenAITTSProvider)


def test_faster_whisper_asr_lazy_loads_and_parses_segments(tmp_path: Path):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"RIFF")

    fake_model = MagicMock()
    fake_model.transcribe.return_value = (
        [
            SimpleNamespace(start=0.0, end=1.5, text=" 你好世界 "),
            SimpleNamespace(start=1.5, end=2.0, text="   "),
            SimpleNamespace(start=2.0, end=4.2, text="今天天气很好"),
        ],
        SimpleNamespace(language="zh"),
    )

    with patch("faster_whisper.WhisperModel", return_value=fake_model) as mock_cls:
        asr = FasterWhisperASR(model_size="small")
        # Lazy: model must not be constructed until transcribe() is called
        mock_cls.assert_not_called()

        segments = asr.transcribe(audio)
        mock_cls.assert_called_once()
        fake_model.transcribe.assert_called_once_with(
            str(audio), language="zh", vad_filter=True
        )

    assert len(segments) == 2
    assert segments[0] == Segment(
        index=0, start_sec=0.0, end_sec=1.5, zh_text="你好世界"
    )
    assert segments[1] == Segment(
        index=1, start_sec=2.0, end_sec=4.2, zh_text="今天天气很好"
    )


def test_openai_whisper_asr_parses_verbose_json(tmp_path: Path):
    audio = tmp_path / "sample.mp3"
    audio.write_bytes(b"ID3")

    fake_response = SimpleNamespace(
        segments=[
            SimpleNamespace(start=0.2, end=1.8, text=" 第一句 "),
            SimpleNamespace(start=2.0, end=3.5, text="第二句"),
        ]
    )
    fake_client = MagicMock()
    fake_client.audio.transcriptions.create.return_value = fake_response

    with patch("openai.OpenAI", return_value=fake_client):
        asr = OpenAIWhisperASR(api_key="sk-test")
        segments = asr.transcribe(audio)

    call_kwargs = fake_client.audio.transcriptions.create.call_args.kwargs
    assert call_kwargs["model"] == "whisper-1"
    assert call_kwargs["response_format"] == "verbose_json"
    assert call_kwargs["language"] == "zh"
    assert [s.zh_text for s in segments] == ["第一句", "第二句"]
    assert [s.index for s in segments] == [0, 1]


def test_free_google_translator_translates_segments():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好"),
        Segment(index=1, start_sec=2.0, end_sec=4.0, zh_text="谢谢"),
    ]
    with patch(
        "backend.providers.ai.translate._translate_via_gtx",
        return_value="สวัสดี\nขอบคุณ",
    ) as mock_gtx:
        result = FreeGoogleTranslator().translate_segments(segs)

    mock_gtx.assert_called_once_with("你好\n谢谢")
    assert [s.th_text for s in result] == ["สวัสดี", "ขอบคุณ"]
    assert [s.start_sec for s in result] == [0.0, 2.0]


def test_free_google_translator_falls_back_when_batch_line_count_mismatches():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好"),
        Segment(index=1, start_sec=2.0, end_sec=4.0, zh_text="谢谢"),
    ]
    with (
        patch(
            "backend.providers.ai.translate._translate_via_gtx",
            side_effect=["merged single line", "สวัสดี", "ขอบคุณ"],
        ),
        patch("backend.providers.ai.translate.time.sleep"),
    ):
        result = FreeGoogleTranslator().translate_segments(segs)

    assert [s.th_text for s in result] == ["สวัสดี", "ขอบคุณ"]


def test_openai_translator_parses_numbered_json_and_enforces_count():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好"),
        Segment(index=1, start_sec=2.0, end_sec=4.5, zh_text="欢迎观看"),
    ]
    fake_client = MagicMock()
    fake_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='```json\n[{"index": 0, "th_text": "หวัดดี"}, {"index": 1, "th_text": "ยินดีต้อนรับ"}]\n```'
                )
            )
        ]
    )

    with patch("openai.OpenAI", return_value=fake_client):
        translator = OpenAITranslator(api_key="sk-test")
        result = translator.translate_segments(segs)

    assert [s.th_text for s in result] == ["หวัดดี", "ยินดีต้อนรับ"]
    sent_messages = fake_client.chat.completions.create.call_args.kwargs["messages"]
    combined_prompt = " ".join(m["content"] for m in sent_messages)
    assert "duration" in combined_prompt.lower()
    assert "2.0" in combined_prompt

    # Mismatched count must raise ValueError
    fake_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='[{"index": 0, "th_text": "หวัดดี"}]'
                )
            )
        ]
    )
    with patch("openai.OpenAI", return_value=fake_client):
        translator = OpenAITranslator(api_key="sk-test")
        with pytest.raises(ValueError, match="count"):
            translator.translate_segments(segs)


def test_gemini_translator_parses_numbered_json():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="开始吧"),
    ]
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = SimpleNamespace(
        text='[{"index": 0, "th_text": "เริ่มกันเลย"}]'
    )

    with patch("google.genai.Client", return_value=fake_client):
        translator = GeminiTranslator(api_key="gm-test")
        result = translator.translate_segments(segs)

    assert len(result) == 1
    assert result[0].th_text == "เริ่มกันเลย"


def test_edge_tts_provider_uses_default_and_override_voice(tmp_path: Path):
    out1 = tmp_path / "line1.mp3"
    out2 = tmp_path / "line2.mp3"
    calls: list[tuple[str, str]] = []

    class FakeCommunicate:
        def __init__(self, text: str, voice: str):
            self.text = text
            self.voice = voice

        async def save(self, path: str) -> None:
            calls.append((self.text, self.voice))
            Path(path).write_bytes(b"mp3-bytes")
            if self.text == "drop":
                raise OSError("connection lost")

    with patch("edge_tts.Communicate", FakeCommunicate), patch(
        "backend.providers.ai.tts.encode_trimmed", lambda src, out: out.write_bytes(src.read_bytes())
    ):
        tts = EdgeTTSProvider()
        with pytest.raises(OSError):
            tts.synthesize("drop", out1)
        assert list(tmp_path.iterdir()) == []
        assert tts.synthesize("สวัสดี", out1) == out1
        assert tts.synthesize("ขอบคุณ", out2, voice="th-TH-NiwatNeural") == out2

    assert calls == [
        ("drop", "th-TH-PremwadeeNeural"),
        ("สวัสดี", "th-TH-PremwadeeNeural"),
        ("ขอบคุณ", "th-TH-NiwatNeural"),
    ]
    assert out1.read_bytes() == b"mp3-bytes"


def test_elevenlabs_tts_provider_posts_multilingual_v2(tmp_path: Path):
    out = tmp_path / "el.mp3"
    fake_resp = MagicMock()
    fake_resp.content = b"elevenlabs-audio"
    fake_resp.raise_for_status = MagicMock()

    with patch("httpx.post", return_value=fake_resp) as mock_post:
        tts = ElevenLabsTTSProvider(api_key="el-key", voice_id="voice-abc")
        result = tts.synthesize("สวัสดีครับ", out)

    assert result == out
    assert out.read_bytes() == b"elevenlabs-audio"
    args, kwargs = mock_post.call_args
    assert "voice-abc" in args[0]
    assert kwargs["headers"]["xi-api-key"] == "el-key"
    assert kwargs["json"]["model_id"] == "eleven_multilingual_v2"
    assert kwargs["json"]["text"] == "สวัสดีครับ"


def test_openai_tts_provider_calls_tts_1(tmp_path: Path):
    out = tmp_path / "oai.mp3"
    fake_client = MagicMock()
    fake_client.audio.speech.create.return_value = SimpleNamespace(
        content=b"openai-audio"
    )

    with patch("openai.OpenAI", return_value=fake_client):
        tts = OpenAITTSProvider(api_key="sk-test")
        result = tts.synthesize("สวัสดี", out)

    assert result == out
    assert out.read_bytes() == b"openai-audio"
    kwargs = fake_client.audio.speech.create.call_args.kwargs
    assert kwargs["model"] == "tts-1"
    assert kwargs["input"] == "สวัสดี"


def test_translators_implement_shorten_without_attribute_error():
    seg = Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="国内没人吃的猪下水", th_text="เครื่องในหมูที่ในจีนไม่มีใครกินเลยจริงๆ")
    assert FreeGoogleTranslator().shorten(seg, 1, 18) == seg.th_text

    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = SimpleNamespace(text="เครื่องในหมูที่จีน")
    with patch("google.genai.Client", return_value=fake_client):
        shortened = GeminiTranslator(api_key="gm-test").shorten(seg, 1, 18)
    assert shortened == "เครื่องในหมูที่จีน"


def test_gemini_translator_splits_long_videos_into_60_segment_batches():
    import json

    segs = [Segment(index=i, start_sec=float(i), end_sec=float(i + 1), zh_text=f"句{i}") for i in range(125)]
    calls: list[int] = []

    def fake_generate(model, contents):
        # Extract JSON array after "Segments:\n"
        arr = json.loads(contents.split("Segments:\n", 1)[1])
        calls.append(len(arr))
        out = [{"index": item["index"], "th_text": f"ไทย{item['index']}"} for item in arr]
        return SimpleNamespace(text=json.dumps(out, ensure_ascii=False))

    fake_client = MagicMock()
    fake_client.models.generate_content.side_effect = fake_generate
    with patch("google.genai.Client", return_value=fake_client):
        res = GeminiTranslator(api_key="gm-test").translate_segments(segs)

    assert calls == [60, 60, 5]
    assert len(res) == 125
    assert res[0].th_text == "ไทย0" and res[124].th_text == "ไทย124"
