"""Paraformer through sherpa-onnx: the default Chinese recogniser, light and quick to load."""
from pathlib import Path
from types import SimpleNamespace

from backend.models import AppSettings
from backend.providers.ai import FunASRParaformer, SherpaParaformerASR, get_asr_provider
from backend.providers.ai import asr


def test_paraformer_zh_is_the_onnx_one_and_funasr_stays_selectable():
    assert isinstance(get_asr_provider(AppSettings(whisper_model="paraformer-zh")), SherpaParaformerASR)
    assert isinstance(get_asr_provider(AppSettings(whisper_model="paraformer-funasr")), FunASRParaformer)
    assert AppSettings().whisper_model == "paraformer-zh"


def test_word_pieces_join_and_the_units_of_a_window_touch():
    """No gap inside a window: a mark landing a character late must not cut "林雨" in two."""
    units = asr._paraformer_units(["我", "ev@@", "ery", "天", "好"], [0.2, 0.5, 0.7, 1.0, 3.0], 10.0, 14.0)
    assert units == [(10.0, 10.2), (10.2, 10.5), (10.5, 11.0), (11.0, 13.3)]
    assert asr._paraformer_units(["好"], [0.5], 0.0, 0.7) == [(0.25, 0.7)]


def test_a_late_mark_does_not_split_a_name(tmp_path: Path, monkeypatch):
    import numpy as np

    monkeypatch.setattr(asr, "_speech_pcm", lambda path: (np.zeros(16000 * 10, np.float32), 16000, [(0.0, 8.0)]))
    engine = SherpaParaformerASR()
    # 雨 is marked a second late, where the breath before 来 really is.
    engine._recognizer = _Recognizer([("我叫林雨来韩国的第一天", list("我叫林雨来韩国的第一天"),
                                       [0.3, 0.46, 0.66, 1.66, 1.88, 2.1, 2.22, 2.34, 2.48, 2.6, 3.32])])
    engine._punct = SimpleNamespace(add_punctuation=lambda text: text + "。")
    assert [s.zh_text for s in engine.transcribe(tmp_path / "a.mp4")] == ["我叫林雨来韩国的第一天。"]


class _Stream:
    def __init__(self):
        self.result = None

    def accept_waveform(self, sr, samples):
        self.samples = samples


class _Recognizer:
    """Answers per window, in the order the windows come."""

    def __init__(self, answers):
        self.answers = list(answers)

    def create_stream(self):
        return _Stream()

    def decode_streams(self, streams):
        for stream in streams:
            text, tokens, times = self.answers.pop(0)
            stream.result = SimpleNamespace(text=text, tokens=tokens, timestamps=times)


class _Punct:
    def add_punctuation(self, text):
        return {"你好吗我很好": "你好吗？我很好。", "开放时间九点": "开放时间九点。"}[text]


def test_transcribe_punctuates_each_window_and_keeps_the_spoken_times(tmp_path: Path, monkeypatch):
    import numpy as np

    monkeypatch.setattr(asr, "_speech_pcm", lambda path: (np.zeros(16000 * 20, np.float32), 16000,
                                                          [(1.0, 4.0), (10.0, 13.0)]))
    engine = SherpaParaformerASR()
    engine._recognizer = _Recognizer([
        ("你好吗我很好", list("你好吗我很好"), [0.0, 0.2, 0.4, 1.0, 1.2, 1.4]),
        ("开放时间九点", list("开放时间九点"), [0.1, 0.3, 0.5, 0.7, 0.9, 1.1]),
    ])
    engine._punct = _Punct()
    segments = engine.transcribe(tmp_path / "a.mp4")
    assert [s.zh_text for s in segments] == ["你好吗？我很好。", "开放时间九点。"]
    assert segments[0].start_sec == 1.0 and segments[1].start_sec == 10.0
    assert 11.4 <= segments[1].end_sec <= 13.0


def test_a_window_with_nothing_said_adds_no_line(tmp_path: Path, monkeypatch):
    import numpy as np

    monkeypatch.setattr(asr, "_speech_pcm", lambda path: (np.zeros(16000 * 5, np.float32), 16000, [(0.0, 3.0)]))
    engine = SherpaParaformerASR()
    engine._recognizer = _Recognizer([("", [], [])])
    engine._punct = _Punct()
    assert engine.transcribe(tmp_path / "a.mp4") == []


def test_a_model_folder_missing_a_file_is_downloaded_again(tmp_path: Path, monkeypatch):
    import huggingface_hub

    calls = []

    def fake(repo, **kw):
        calls.append(kw.get("force_download", False))
        folder = tmp_path / repo.replace("/", "_")
        folder.mkdir(exist_ok=True)
        if kw.get("force_download"):
            for name in kw["allow_patterns"]:
                (folder / name).write_bytes(b"x")
        return str(folder)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake)
    folder = asr.onnx_model_dir("org/model", ["model.int8.onnx", "tokens.txt"])
    assert (folder / "tokens.txt").is_file() and calls[-1] is True
