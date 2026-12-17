import io

from backend import warmup


def test_warmup_reports_each_model_then_ocr(monkeypatch):
    fetched = []
    monkeypatch.setattr("backend.providers.ai.asr._funasr_model_dir", lambda alias: fetched.append(alias) or ("/m", "hf"))
    monkeypatch.setattr("backend.pipeline.screen_text._engine", lambda: fetched.append("ocr"))
    out = io.StringIO()
    assert warmup.main([], out=out) == 0
    lines = out.getvalue().splitlines()
    assert fetched == ["paraformer-zh", "fsmn-vad", "ct-punc", "ocr"]
    assert [line.split(" ", 2)[1] for line in lines] == ["0.25", "0.5", "0.75", "1.0"]
    assert all(line.startswith("PROGRESS ") for line in lines)
    assert lines[-1] == "PROGRESS 1.0 Đang nạp bộ đọc chữ (OCR)"


def test_warmup_reports_a_failed_download(monkeypatch):
    def fail(alias):
        raise RuntimeError("no network")

    monkeypatch.setattr("backend.providers.ai.asr._funasr_model_dir", fail)
    out = io.StringIO()
    assert warmup.main([], out=out) == 1
    assert out.getvalue().splitlines()[-1].startswith("ERROR ")
    assert "no network" in out.getvalue()
