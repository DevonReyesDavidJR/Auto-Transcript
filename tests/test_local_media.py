from unittest.mock import Mock

import pytest

from backend.models import Segment
from backend.pipeline import orchestrator, video
from test_orchestrator import _setup_db_and_video


def test_short_canvas_boundary():
    assert video.series_resolution(180) == "portrait"
    assert video.series_resolution(181) == "original"
    assert video.compute_target_dimensions(1920, 1080, "portrait") == (1080, 1920)


def test_require_thai(monkeypatch):
    from backend.providers.ai import local
    seg = Segment(index=0, start_sec=0, end_sec=1, zh_text="你好")
    monkeypatch.setattr(local, "_translate", lambda *args: "你好")
    with pytest.raises(ValueError, match="Thai"):
        local.LocalTranslator().translate_segments([seg])
    monkeypatch.setattr(local, "_translate", lambda *args: "สวัสดี")
    assert local.translate_text("你好") == "สวัสดี"


def test_retry_twice_then_block(tmp_path, monkeypatch):
    paths, db, vid = _setup_db_and_video(tmp_path)
    raw = paths.raw_dir / "input.mp4"
    raw.touch()
    db.update_video_status(vid, "review_ready", raw_path=str(raw), no_vocals_path=str(raw))
    db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=4, zh_text="你好", th_text="สวัสดีครับ")])
    tts = Mock()
    translator = Mock()
    translator.shorten.side_effect = ["สวัสดี", "หวัดดี"]
    monkeypatch.setattr(orchestrator, "get_tts_provider", lambda settings: tts)
    monkeypatch.setattr(orchestrator, "get_translation_provider", lambda settings: translator)
    monkeypatch.setattr(orchestrator, "probe_audio_duration", lambda path: 4 if path == raw else 7)
    job = db.create_job(vid, "render")
    orchestrator.PipelineOrchestrator(db, paths).render_video(vid, job, automatic=True)
    assert db.get_job(job).status == "blocked"
    assert translator.shorten.call_count == 2
    assert tts.synthesize.call_count == 3
    assert db.get_segments(vid)[0].th_text == "หวัดดี"


@pytest.mark.parametrize(("source", "expected"), [
    ("四川麻婆豆腐", "เต้าหู้ผัดพริกเสฉวน"),
    ("加入生姜和大蒜", "ใส่ขิงและกระเทียม"),
    ("家常菜合集", "รวมเมนูอาหารทำเองที่บ้าน"),
])
def test_cooking_terms(source, expected, monkeypatch):
    from backend.providers.ai import local
    monkeypatch.setattr(local, "_translate", lambda *args: "ผิด")
    assert local.translate_text(source) == expected


@pytest.mark.parametrize(("source", "bad"), [
    ("一人只要九千韩元", "ราคาคนละ 9,000 กิโลกรัม"),
    ("可口的猪肉", "หมูหมูหมูหมูหมู"),
    ("牛肉丸", "สมัครสมาชิกฟรี"),
])
def test_block_suspect_translation(monkeypatch, source, bad):
    from backend.providers.ai import local
    monkeypatch.setattr(local, "_translate", lambda *args: bad)
    with pytest.raises(ValueError):
        local.translate_text(source)


def test_demucs_uses_cached_model(tmp_path, monkeypatch):
    from backend.pipeline import audio
    source = tmp_path / "input.mp4"
    source.touch()
    def run(cmd, **kwargs):
        if cmd[0] == "ffmpeg":
            return
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        stems = tmp_path / "demucs/htdemucs/source_audio"
        stems.mkdir(parents=True)
        for name in ("vocals", "no_vocals"):
            (stems / f"{name}.wav").touch()
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.setattr(audio.subprocess, "run", run)
    audio.separate_vocals_demucs(source, tmp_path)


def test_price_translation():
    from backend.providers.ai.local import translate_text
    assert translate_text("一人只要9000韩元") == "คนละ 9000 วอน"
