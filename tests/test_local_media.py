from unittest.mock import Mock

import pytest

from backend.models import BlurBox, Segment
from backend.pipeline import orchestrator, video
from test_orchestrator import _setup_db_and_video


@pytest.mark.parametrize(("size", "box", "expected"), [
    ((1920, 1080), BlurBox(y_pct=0.8, h_pct=0.1), BlurBox(y_pct=0.8, h_pct=0.1)),
    ((1920, 1080), BlurBox(), BlurBox(y_pct=0.79)),
    ((1080, 1920), BlurBox(), BlurBox()),
])
def test_automatic_render_keeps_source_ratio_and_blur_box(tmp_path, monkeypatch, size, box, expected):
    paths, db, vid = _setup_db_and_video(tmp_path)
    raw = paths.raw_dir / "input.mp4"
    raw.touch()
    db.update_video_status(vid, "review_ready", raw_path=str(raw), no_vocals_path=str(raw), blur_box=box)
    db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=4, zh_text="你好", th_text="สวัสดี")])
    render = Mock()
    monkeypatch.setattr(orchestrator, "get_tts_provider", lambda settings: Mock())
    monkeypatch.setattr(orchestrator, "get_translation_provider", lambda settings: Mock())
    monkeypatch.setattr(orchestrator, "probe_audio_duration", lambda path: 4)
    monkeypatch.setattr(orchestrator, "_probe_video_dimensions", lambda path: size)
    monkeypatch.setattr(orchestrator, "mix_dubbed_audio", Mock())
    monkeypatch.setattr(orchestrator, "render_shorts_video", render)
    job = db.create_job(vid, "render")
    orchestrator.PipelineOrchestrator(db, paths).render_video(vid, job, automatic=True)
    assert db.get_job(job).status == "completed", db.get_job(job).error
    assert render.call_args.kwargs["blur_box"] == expected
    assert video.compute_target_dimensions(*size, render.call_args.kwargs["output_resolution"]) == size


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


def test_glossary_prefers_longest_term():
    from backend.providers.ai.local import _glossary
    assert _glossary("洋葱炒五花肉") == {"五花肉": "หมูสามชั้น", "洋葱": "หอมใหญ่"}
    assert _glossary("洋葱和葱花") == {"洋葱": "หอมใหญ่", "葱花": "ต้นหอมซอย"}
    assert _glossary("天还没亮") == {}


def test_shorten_keeps_fullest_fitting_version_or_shortest(monkeypatch):
    from backend.providers.ai import local
    versions = iter(["你好", "สวัสดี", "หวัดดี\ufffd", "ดี", "สวัสดีครับ", "สวัสดี"])
    monkeypatch.setattr(local, "_translate", lambda *args: next(versions))
    seg = Segment(index=0, start_sec=0, end_sec=1, zh_text="早", th_text="สวัสดีตอนเช้า")
    assert local.LocalTranslator().shorten(seg, 1, 0) == "ดี"


def test_traditional_caption_matches_glossary():
    from backend.providers.ai.local import translate_text
    assert translate_text("雞蛋") == "ไข่ไก่"
    assert translate_text("一人只要9000韓元") == "คนละ 9000 วอน"


def test_shorten_prefers_fuller_text_that_fits(monkeypatch):
    from backend.providers.ai import local
    versions = iter(["กข", "กขคง", "กขคงจฉ", "ก", "กขค", "กขคงจ"])
    monkeypatch.setattr(local, "_translate", lambda *args: next(versions))
    seg = Segment(index=0, start_sec=0, end_sec=1, zh_text="你好", th_text="กขคงจฉชซ")
    assert local.LocalTranslator().shorten(seg, 1, 4.5) == "กขคง"


def test_manual_render_shortens_unless_overflow_is_accepted(tmp_path, monkeypatch):
    for accept in (False, True):
        paths, db, vid = _setup_db_and_video(tmp_path / str(accept))
        raw = paths.raw_dir / "input.mp4"
        raw.touch()
        db.update_video_status(vid, "review_ready", raw_path=str(raw), no_vocals_path=str(raw))
        db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=4, zh_text="你好", th_text="ก" * 20)])
        translator = Mock()
        translator.translate_segments.side_effect = ValueError
        translator.shorten.return_value = "ก" * 8
        monkeypatch.setattr(orchestrator, "get_tts_provider", lambda settings: Mock(
            synthesize=lambda text, out: out.write_text(text) and out))
        monkeypatch.setattr(orchestrator, "get_translation_provider", lambda settings: translator)
        # Half a second per character: 20 take 10 s, and 8 take 4 s.
        monkeypatch.setattr(orchestrator, "probe_audio_duration", lambda path: len(path.read_text()) / 2)
        monkeypatch.setattr(orchestrator, "_probe_video_dimensions", lambda path: (1080, 1920))
        monkeypatch.setattr(orchestrator, "mix_dubbed_audio", Mock())
        monkeypatch.setattr(orchestrator, "render_shorts_video", Mock())
        job = db.create_job(vid, "render")
        orchestrator.PipelineOrchestrator(db, paths).render_video(vid, job, accept)
        assert db.get_job(job).status == "completed", db.get_job(job).error
        assert len(db.get_segments(vid)[0].th_text) == (20 if accept else 8)
        if not accept:
            assert translator.shorten.call_count == 1
            assert translator.shorten.call_args.args[2] == pytest.approx(20 * 4 * 1.3 / 10 * 0.97)
