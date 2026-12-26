import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.models import AppSettings, Segment
from backend.providers.ai import (
    get_asr_provider,
    get_translation_provider,
    validate_provider_settings,
)
from backend.providers.ai.asr import (
    FasterWhisperASR,
    FunASRParaformer,
    SherpaParaformerASR,
    OpenAIWhisperASR,
    to_simplified_chinese,
)
from backend.providers.ai.local import LocalTranslator
from backend.providers.ai.base import ProviderConfigError
from backend.providers.ai.translate import (
    FreeGoogleTranslator,
    GeminiTranslator,
    OpenAITranslator,
)


def test_default_settings_resolve_to_local_providers_with_no_keys():
    settings = AppSettings()
    validate_provider_settings(settings)
    assert isinstance(get_asr_provider(settings), SherpaParaformerASR)
    assert isinstance(
        get_asr_provider(settings.model_copy(update={"whisper_model": "large-v3-turbo"})),
        FasterWhisperASR,
    )
    assert isinstance(get_translation_provider(settings), LocalTranslator)


def test_paid_provider_without_key_fails_fast():
    settings_oai = AppSettings(translation_provider="openai", openai_api_key="")
    with pytest.raises(ProviderConfigError, match="OpenAI"):
        validate_provider_settings(settings_oai)

    settings_gemini = AppSettings(translation_provider="gemini", gemini_api_key="   ")
    with pytest.raises(ProviderConfigError, match="Gemini"):
        validate_provider_settings(settings_gemini)

    settings_asr = AppSettings(asr_provider="openai", openai_api_key="")
    with pytest.raises(ProviderConfigError, match="OpenAI"):
        get_asr_provider(settings_asr)


def test_unknown_provider_raises_config_error():
    with pytest.raises(ProviderConfigError, match="ASR"):
        validate_provider_settings(AppSettings(asr_provider="unknown"))
    with pytest.raises(ProviderConfigError, match="translation"):
        validate_provider_settings(AppSettings(translation_provider="unknown"))


def test_paid_providers_resolve_when_keys_present():
    settings = AppSettings(
        asr_provider="openai",
        translation_provider="gemini",
        openai_api_key="sk-test",
        gemini_api_key="gm-test",
    )
    validate_provider_settings(settings)
    assert isinstance(get_asr_provider(settings), OpenAIWhisperASR)
    assert isinstance(get_translation_provider(settings), GeminiTranslator)

    oai_settings = AppSettings(
        translation_provider="openai",
        openai_api_key="sk-test",
    )
    validate_provider_settings(oai_settings)
    assert isinstance(get_translation_provider(oai_settings), OpenAITranslator)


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
            str(audio),
            language="zh",
            vad_filter=True,
            initial_prompt="以下是普通话字幕。",
            condition_on_previous_text=False,
            word_timestamps=True,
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



def test_a_line_the_model_drops_is_asked_for_again_alone():
    from backend.providers.ai.translate import _translate_in_llm_batches

    segs = [Segment(index=i, start_sec=i, end_sec=i + 1, zh_text=f"第{i}句") for i in range(10)]
    asked = []

    def call(batch):
        asked.append([s.index for s in batch])
        keep = batch if len(batch) == 1 else [s for s in batch if s.index != 4]  # the film case: 9 of 10
        return json.dumps([{"index": s.index, "th_text": f"line {s.index}"} for s in keep])

    result = _translate_in_llm_batches(segs, call, lang="en")
    assert [s.th_text for s in result] == [f"line {i}" for i in range(10)]
    assert asked[-1] == [4]


_FILM = ["你给我站住", "我说了不是我干的", "那你为什么", "会出现在这里", "我只是路过", "你当我傻吗"]
_ENGLISH = ["Stop right there", "I said it wasn't me", "Then why", "are you here", "I was just passing by",
            "Do you think I'm stupid"]


def test_a_model_that_moves_lines_up_is_caught_by_the_copied_chinese_and_asked_again():
    from backend.providers.ai.translate import _translate_in_llm_batches

    segs = [Segment(index=i, start_sec=i, end_sec=i + 1, zh_text=zh) for i, zh in enumerate(_FILM)]
    asked = []

    def call(batch):
        asked.append([s.index for s in batch])
        if len(batch) == len(segs):
            # "Then why are you here" lands on line 2, and every later line slides up one,
            # numbered as before: line k carries line k+1's Chinese and English
            shifted = [{"index": 0, "zh_text": _FILM[0], "th_text": _ENGLISH[0]},
                       {"index": 1, "zh_text": _FILM[1], "th_text": _ENGLISH[1]},
                       {"index": 2, "zh_text": "那你为什么会出现在这里", "th_text": "Then why are you here"}]
            shifted += [{"index": i, "zh_text": _FILM[i + 1], "th_text": _ENGLISH[i + 1]} for i in (3, 4)]
            shifted.append({"index": 5, "zh_text": "", "th_text": ""})
            return json.dumps(shifted, ensure_ascii=False)
        return json.dumps([{"index": s.index, "zh_text": s.zh_text, "th_text": _ENGLISH[s.index]} for s in batch],
                          ensure_ascii=False)

    result = _translate_in_llm_batches(segs, call, lang="en")
    assert [s.th_text for s in result] == _ENGLISH
    assert asked == [[0, 1, 2, 3, 4, 5], [2, 3, 4, 5]]


def test_the_copied_chinese_may_lose_punctuation_or_change_script():
    from backend.providers.ai.translate import _parse_llm_translations

    segs = [Segment(index=0, start_sec=0, end_sec=1, zh_text="你进来干什么！"),
            Segment(index=1, start_sec=1, end_sec=2, zh_text="是梦")]
    answer = [{"index": 0, "zh_text": "你進來幹什麼", "th_text": "Why did you come in"},
              {"index": 1, "th_text": "It was a dream"}]  # an answer without the copy still counts
    assert [s.th_text for s in _parse_llm_translations(json.dumps(answer, ensure_ascii=False), segs)] == [
        "Why did you come in", "It was a dream"]


def test_the_prompts_ask_for_the_chinese_back_and_no_moved_words():
    from backend.providers.ai.translate import llm_prompt

    for lang in ("th", "en"):
        assert '"zh_text"' in llm_prompt(lang) and "never move words between segments" in llm_prompt(lang)


def test_an_answer_with_no_usable_lines_is_still_an_error():
    from backend.providers.ai.translate import _parse_llm_translations

    segs = [Segment(index=0, start_sec=0, end_sec=1, zh_text="你好"), Segment(index=1, start_sec=1, end_sec=2, zh_text="好")]
    with pytest.raises(ValueError, match="count"):
        _parse_llm_translations('[{"text": "hi"}]', segs)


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


def test_gemini_translator_splits_long_videos_into_30_segment_batches():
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

    assert calls == [30, 30, 30, 30, 5]
    assert len(res) == 125
    assert res[0].th_text == "ไทย0" and res[124].th_text == "ไทย124"


def test_opencc_to_simplified_chinese_converts_traditional():
    assert to_simplified_chinese("四川麻婆豆腐、雞蛋、麵條、這裏") == "四川麻婆豆腐、鸡蛋、面条、这里"


def test_funasr_paraformer_parses_sentence_info_and_normalizes_chinese(tmp_path: Path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"fake")

    fake_model = MagicMock()
    fake_model.generate.return_value = [
        {
            "sentence_info": [
                {"start": 500, "end": 2300, "text": "歡迎來到這裏。"},
                {"start": 2500, "end": 4100, "text": "今天做雞蛋麵！"},
            ]
        }
    ]

    with (
        patch("backend.providers.ai.asr.subprocess.run") as mock_run,
        patch("funasr.AutoModel", return_value=fake_model),
        patch("backend.providers.ai.asr._funasr_model_dir", side_effect=lambda alias: (alias, "hf")),
    ):
        segs = FunASRParaformer().transcribe(video)

    assert any(
        call.args and call.args[0][:3] == ["ffmpeg", "-y", "-i"]
        for call in mock_run.call_args_list
    )
    assert len(segs) == 2
    assert segs[0] == Segment(index=0, start_sec=0.5, end_sec=2.3, zh_text="欢迎来到这里。")
    assert segs[1] == Segment(index=1, start_sec=2.5, end_sec=4.1, zh_text="今天做鸡蛋面！")


def test_sherpa_sensevoice_and_ollama_provider_resolution_and_translation():
    from backend.providers.ai import OllamaTranslator, SherpaSenseVoiceASR

    s_asr = AppSettings(whisper_model="sensevoice-onnx")
    assert isinstance(get_asr_provider(s_asr), SherpaSenseVoiceASR)

    s_mt = AppSettings(translation_provider="ollama", ollama_model="qwen2.5:7b")
    translator = get_translation_provider(s_mt)
    assert isinstance(translator, OllamaTranslator)

    segs = [Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好")]
    fake_resp = MagicMock()
    fake_resp.json.return_value = {"message": {"content": '[{"index": 0, "th_text": "สวัสดี"}]'}}
    fake_resp.raise_for_status = MagicMock()
    with patch("backend.providers.ai.translate.httpx.post", return_value=fake_resp) as mock_post:
        out = translator.translate_segments(segs)
    assert out[0].th_text == "สวัสดี"
    assert mock_post.call_args.kwargs["json"]["model"] == "qwen2.5:7b"


def _cues(text, units):
    from backend.providers.ai.asr import _speech_cues, _timed_chars

    return [(c.start_sec, c.end_sec, c.zh_text) for c in _speech_cues(_timed_chars(text, 0, 60, units))]


def test_cues_use_the_spoken_time_of_each_character():
    # "二、" is spoken right before its dish, after a pause. The last line has an unmarked pause in it.
    units = [(i * 0.3, i * 0.3 + 0.3) for i in range(4)]
    units += [(3.0, 3.2)] + [(3.2 + i * 0.3, 3.5 + i * 0.3) for i in range(4)]
    units += [(6.0 + i * 0.4, 6.4 + i * 0.4) for i in range(3)] + [(9.0 + i * 0.4, 9.4 + i * 0.4) for i in range(3)]
    cues = _cues("南昌盖饭。二、浙江面条。鱼生饭烤面包", units)
    assert [(round(a, 1), round(b, 1), t) for a, b, t in cues] == [
        (0.0, 1.2, "南昌盖饭。"), (3.0, 4.4, "二、浙江面条。"), (6.0, 7.2, "鱼生饭"), (9.0, 10.2, "烤面包")]


def test_a_natural_breath_starts_a_new_line_but_a_word_gap_does_not():
    # 你今天去哪里了 | 300 ms breath | 我一直在等你: two lines. Gaps of 50-200 ms between words keep a line whole.
    units = [(i * 0.25, i * 0.25 + 0.2) for i in range(7)]  # 50 ms between characters
    units += [(2.05 + i * 0.25, 2.05 + i * 0.25 + 0.2) for i in range(6)]  # after a 300 ms breath
    cues = _cues("你今天去哪里了我一直在等你", units)
    assert [t for _, _, t in cues] == ["你今天去哪里了", "我一直在等你"]
    units = [(i * 0.4, i * 0.4 + 0.2) for i in range(13)]  # 200 ms between every character
    assert [t for _, _, t in _cues("你今天去哪里了我一直在等你", units)] == ["你今天去哪里了我一直在等你"]


def test_cues_never_overlap_and_stay_short_enough_to_read():
    cues = _cues("这样一家在当地经营五十多年的屋台老店究竟是如何运转的呢看到吧，好", None)
    assert all(len(t) <= 28 for _, _, t in cues)
    assert all(a[1] <= b[0] for a, b in zip(cues, cues[1:]))
    assert all(e > s for s, e, _ in cues)
    assert _cues("", None) == [] and _cues("。，", None) == []


def test_sensevoice_tokens_keep_their_own_times():
    from backend.providers.ai.asr import _speech_cues, _token_chars

    chars = _token_chars(["鱼", "饭", "1", "、", "面", "包"], [1.5, 1.8, 4.5, 4.8, 5.1, 5.3], 30.0, 36.0)
    assert [(c.start_sec, c.zh_text) for c in _speech_cues(chars)] == [(31.5, "鱼饭"), (34.5, "1、面包")]


def test_funasr_model_dir_falls_back_to_modelscope_when_huggingface_fails(tmp_path: Path):
    from backend.providers.ai.asr import _funasr_model_dir

    ms_dir = tmp_path / "punc"
    ms_dir.mkdir()
    (ms_dir / "configuration.json").write_text("{}")
    (ms_dir / "model.pt").write_bytes(b"weights")

    with (
        patch("huggingface_hub.snapshot_download", side_effect=OSError("connection reset")),
        patch("modelscope.hub.snapshot_download.snapshot_download", return_value=str(ms_dir)) as ms,
    ):
        assert _funasr_model_dir("ct-punc") == (str(ms_dir), "ms")
    ms.assert_called_once_with("iic/punc_ct-transformer_cn-en-common-vocab471067-large")


def test_funasr_model_dir_reports_both_failures():
    from backend.providers.ai.asr import _funasr_model_dir

    with (
        patch("huggingface_hub.snapshot_download", side_effect=OSError("hf down")),
        patch("modelscope.hub.snapshot_download.snapshot_download", side_effect=OSError("ms down")),
        pytest.raises(RuntimeError, match="ct-punc.*hf down.*ms down"),
    ):
        _funasr_model_dir("ct-punc")


def test_each_batch_after_the_first_carries_the_last_three_translated_lines():
    from backend.providers.ai.translate import _translate_in_llm_batches

    segs = [Segment(index=i, start_sec=i, end_sec=i + 1, zh_text=f"第{i}句") for i in range(7)]
    contexts = []

    def call(batch, context=()):
        contexts.append([(s.index, s.th_text) for s in context])
        return json.dumps([{"index": s.index, "th_text": f"line {s.index}"} for s in batch])

    result = _translate_in_llm_batches(segs, call, batch_size=3, lang="en", with_context=True)
    assert [s.th_text for s in result] == [f"line {i}" for i in range(7)]
    assert contexts == [[], [(0, "line 0"), (1, "line 1"), (2, "line 2")],
                        [(3, "line 3"), (4, "line 4"), (5, "line 5")]]


def test_the_context_lines_go_before_the_segments_marked_as_not_to_translate():
    from backend.providers.ai.translate import _build_llm_payload, llm_user_content

    seg = Segment(index=5, start_sec=5, end_sec=6, zh_text="会出现在这里")
    before = Segment(index=4, start_sec=4, end_sec=5, zh_text="那你为什么", th_text="Then why")
    assert llm_user_content([seg]) == _build_llm_payload([seg])
    text = llm_user_content([seg], [before])
    assert text.index("Then why") < text.index("会出现在这里")
    assert "do not translate" in text.lower() and text.endswith(_build_llm_payload([seg]))


def test_a_funasr_folder_without_its_weights_is_not_a_model(tmp_path):
    """An interrupted download leaves the config but no model.pt: FunASR would then run with random
    weights and write gibberish, so such a folder must be fetched again."""
    from backend.providers.ai.asr import _is_funasr_model_dir

    (tmp_path / "configuration.json").write_text("{}")
    (tmp_path / "config.yaml").write_text("x: 1")
    assert not _is_funasr_model_dir(tmp_path)
    (tmp_path / "model.pt").write_bytes(b"")
    assert not _is_funasr_model_dir(tmp_path)
    (tmp_path / "model.pt").write_bytes(b"weights")
    assert _is_funasr_model_dir(tmp_path)


def test_funasr_downloads_again_when_the_cached_folder_lacks_weights(tmp_path, monkeypatch):
    import huggingface_hub
    from backend.providers.ai import asr

    partial = tmp_path / "partial"
    partial.mkdir()
    (partial / "configuration.json").write_text("{}")
    calls = []

    def fake_download(repo, **kw):
        calls.append(kw)
        if kw.get("force_download"):
            (partial / "model.pt").write_bytes(b"weights")
        return str(partial)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_download)
    assert asr._funasr_model_dir("paraformer-zh") == (str(partial), "hf")
    assert [c.get("force_download", False) for c in calls] == [False, True]
