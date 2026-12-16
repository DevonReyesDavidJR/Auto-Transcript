from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta, Segment
from backend.pipeline.orchestrator import PipelineOrchestrator


@pytest.fixture(autouse=True)
def _no_local_model(monkeypatch):
    translator = MagicMock()
    translator.translate_segments.side_effect = ValueError("no model in tests")
    translator.shorten.side_effect = lambda seg, attempt, limit: seg.th_text
    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider", lambda s: translator)


def _setup_db_and_video(tmp_path: Path, duration_sec: float = 4.0) -> tuple[AppPaths, Database, int]:
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    vid_id = db.upsert_video(
        DouyinVideoMeta(
            douyin_id="999",
            title="Clip",
            like_count=90000,
            duration_sec=duration_sec,
            video_url="http://example.com/v/999",
        ),
        channel_id=None,
    )
    return paths, db, vid_id


def test_render_pauses_with_overflow_blocked_when_tts_exceeds_slot(
    tmp_path: Path, monkeypatch
):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=4.0)
    raw = paths.raw_dir / "999.mp4"
    no_vocals = paths.work_dir / str(vid_id) / "no_vocals.wav"
    no_vocals.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"fake")
    no_vocals.write_bytes(b"fake")
    db.update_video_status(
        vid_id, "review_ready", raw_path=str(raw), no_vocals_path=str(no_vocals)
    )
    db.replace_segments(
        vid_id,
        [Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="你好", th_text="ยาวมาก")],
    )

    fake_tts = MagicMock()
    fake_tts.synthesize.side_effect = (
        lambda text, out, voice=None: out.write_bytes(b"tts") or out
    )
    mix_mock = MagicMock()
    render_mock = MagicMock()
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_tts_provider", lambda s: fake_tts
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.probe_audio_duration", lambda p: 6.0
    )  # 6.0s > 4.0s * 1.30 (last segment slot extends to video duration 4.0s)
    monkeypatch.setattr("backend.pipeline.orchestrator.mix_dubbed_audio", mix_mock)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", render_mock)

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id, allow_overflow=False)

    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "overflow_blocked"
    assert video.overflow_segment_ids == [0]
    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "blocked"
    mix_mock.assert_not_called()
    render_mock.assert_not_called()


def test_prepare_video_happy_path(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)

    fake_douyin = MagicMock()

    def _fake_download(meta: DouyinVideoMeta, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"raw-video")
        return dest

    fake_douyin.download_video.side_effect = _fake_download

    def _fake_preview(video_path: Path, out_jpg: Path, at_sec: float = 1.0) -> tuple[int, int]:
        out_jpg.parent.mkdir(parents=True, exist_ok=True)
        out_jpg.write_bytes(b"jpg")
        return (1080, 1920)

    def _fake_demucs(video_path: Path, work_dir: Path) -> tuple[Path, Path]:
        work_dir.mkdir(parents=True, exist_ok=True)
        vocals = work_dir / "vocals.wav"
        no_vocals = work_dir / "no_vocals.wav"
        vocals.write_bytes(b"vocals")
        no_vocals.write_bytes(b"bgm")
        return vocals, no_vocals

    fake_asr = MagicMock()
    fake_asr.transcribe.return_value = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好世界"),
        Segment(index=1, start_sec=2.5, end_sec=5.0, zh_text="欢迎观看"),
    ]

    fake_translator = MagicMock()
    fake_translator.translate_segments.side_effect = lambda segs: [
        seg.model_copy(update={"th_text": f"แปล {seg.index}"}) for seg in segs
    ]

    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_douyin_provider", lambda s: fake_douyin
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.extract_preview_frame", _fake_preview
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.separate_vocals_demucs", _fake_demucs
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_asr_provider", lambda s: fake_asr
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_translation_provider",
        lambda s: fake_translator,
    )

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "prepare")
    orch.prepare_video(vid_id, job_id)

    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "review_ready"
    assert video.raw_path is not None and Path(video.raw_path).is_file()
    assert video.no_vocals_path is not None and Path(video.no_vocals_path).is_file()
    assert video.preview_frame_path is not None and Path(video.preview_frame_path).is_file()

    assert video.th_title == "แปล 0"

    segments = db.get_segments(vid_id)
    assert len(segments) == 2
    assert segments[0].th_text == "แปล 0"
    assert segments[0].max_recommended_chars > 0
    assert segments[0].estimated_overflow is False

    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "completed"
    assert job.progress == 100
    assert job.error is None


def test_render_video_happy_path(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    no_vocals = paths.work_dir / str(vid_id) / "no_vocals.wav"
    no_vocals.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"fake")
    no_vocals.write_bytes(b"fake")
    db.update_video_status(
        vid_id, "review_ready", raw_path=str(raw), no_vocals_path=str(no_vocals)
    )
    db.replace_segments(
        vid_id,
        [
            Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好", th_text="สวัสดี"),
            Segment(index=1, start_sec=2.5, end_sec=5.0, zh_text="谢谢", th_text="ขอบคุณ"),
        ],
    )

    fake_tts = MagicMock()

    def _fake_tts(text: str, out: Path, voice: str | None = None) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"tts")
        return out

    fake_tts.synthesize.side_effect = _fake_tts

    mix_calls: list[dict] = []

    def _fake_mix(no_vocals_path, tts_clips, output_audio_path, duck_db=-12.0):
        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        output_audio_path.write_bytes(b"mixed")
        mix_calls.append({"clips": tts_clips, "duck_db": duck_db})
        return output_audio_path

    def _fake_png(text, output_path, frame_width, font_path, font_size=48):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"png")
        return output_path

    render_calls: list[dict] = []

    def _fake_render(
        raw_video,
        mixed_audio,
        segments,
        subtitle_pngs,
        blur_box,
        output_mp4,
        sub_y_pct=0.75,
        output_resolution="original",
    ):
        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        output_mp4.write_bytes(b"mp4")
        render_calls.append({"subtitle_pngs": subtitle_pngs, "output_mp4": output_mp4})
        return output_mp4

    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_tts_provider", lambda s: fake_tts
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.probe_audio_duration", lambda p: 1.8
    )
    monkeypatch.setattr("backend.pipeline.orchestrator.mix_dubbed_audio", _fake_mix)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_subtitle_png", _fake_png)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", _fake_render)
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.resolve_thai_font", lambda: tmp_path / "font.ttf"
    )

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id, allow_overflow=False)

    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "exported"
    assert video.output_path is not None and Path(video.output_path).is_file()
    assert video.overflow_segment_ids == []

    srt_path = paths.outputs_dir / "999_thai.srt"
    assert srt_path.is_file()
    assert "สวัสดี" in srt_path.read_text(encoding="utf-8")

    assert len(mix_calls) == 1
    assert len(mix_calls[0]["clips"]) == 2
    assert len(render_calls) == 1
    assert len(render_calls[0]["subtitle_pngs"]) == 2

    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "completed"
    assert job.progress == 100


def test_render_video_allows_overflow_when_flag_enabled(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=4.0)
    raw = paths.raw_dir / "999.mp4"
    no_vocals = paths.work_dir / str(vid_id) / "no_vocals.wav"
    no_vocals.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"fake")
    no_vocals.write_bytes(b"fake")
    db.update_video_status(
        vid_id, "review_ready", raw_path=str(raw), no_vocals_path=str(no_vocals)
    )
    db.replace_segments(
        vid_id,
        [Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="你好", th_text="ยาวมาก")],
    )

    fake_tts = MagicMock()
    fake_tts.synthesize.side_effect = (
        lambda text, out, voice=None: out.write_bytes(b"tts") or out
    )

    def _fake_mix(no_vocals_path, tts_clips, output_audio_path, duck_db=-12.0):
        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        output_audio_path.write_bytes(b"mixed")
        return output_audio_path

    def _fake_png(text, output_path, frame_width, font_path, font_size=48):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"png")
        return output_path

    def _fake_render(
        raw_video,
        mixed_audio,
        segments,
        subtitle_pngs,
        blur_box,
        output_mp4,
        sub_y_pct=0.75,
        output_resolution="original",
    ):
        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        output_mp4.write_bytes(b"mp4")
        return output_mp4

    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_tts_provider", lambda s: fake_tts
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.probe_audio_duration", lambda p: 6.0
    )
    monkeypatch.setattr("backend.pipeline.orchestrator.mix_dubbed_audio", _fake_mix)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_subtitle_png", _fake_png)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", _fake_render)
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.resolve_thai_font", lambda: tmp_path / "font.ttf"
    )

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id, allow_overflow=True)

    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "exported"
    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "completed"
    assert job.progress == 100


def test_prepare_video_error_captures_failed_job_state(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=4.0)

    fake_douyin = MagicMock()
    fake_douyin.download_video.side_effect = RuntimeError("network timeout")
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_douyin_provider", lambda s: fake_douyin
    )

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "prepare")
    orch.prepare_video(vid_id, job_id)

    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "failed"
    assert job.error is not None and "network timeout" in job.error
    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "error"


def test_render_video_error_captures_failed_job_state(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=4.0)
    raw = paths.raw_dir / "999.mp4"
    no_vocals = paths.work_dir / str(vid_id) / "no_vocals.wav"
    no_vocals.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"fake")
    no_vocals.write_bytes(b"fake")
    db.update_video_status(
        vid_id, "review_ready", raw_path=str(raw), no_vocals_path=str(no_vocals)
    )
    db.replace_segments(
        vid_id,
        [Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="你好", th_text="สวัสดี")],
    )

    fake_tts = MagicMock()
    fake_tts.synthesize.side_effect = RuntimeError("tts service unavailable")
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_tts_provider", lambda s: fake_tts
    )

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id)

    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "failed"
    assert job.error is not None and "tts service unavailable" in job.error
    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "error"


def test_thai_title_is_cleaned_limited_and_names_the_export(tmp_path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path)
    translator = MagicMock()
    translator.translate_segments.side_effect = lambda segs: [
        segs[0].model_copy(update={"th_text": "หมู/ไก่: " + "อร่อย " * 30})]
    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider", lambda s: translator)
    orch = PipelineOrchestrator(db, paths)
    video = db.get_video(vid_id).model_copy(update={"title": "好吃的猪肉 #美食 #热门"})
    orch._ensure_thai_title(video, None)
    assert translator.translate_segments.call_args.args[0][0].zh_text == "好吃的猪肉"
    saved = db.get_video(vid_id)
    assert len(saved.th_title) <= 100 and saved.th_title.endswith("อร่อย")
    stem = orch._output_stem(vid_id)
    assert stem.startswith("หมู ไก่ อร่อย")

    (paths.outputs_dir / f"{stem}.mp4").touch()
    assert orch._output_stem(vid_id) == f"{stem} 999"  # another video's export is never overwritten
    db.update_video_status(vid_id, "exported", output_path=str(paths.outputs_dir / f"{stem}.mp4"))
    assert orch._output_stem(vid_id) == stem

    db.set_thai_title(vid_id, "ชื่อที่แก้เอง")
    orch._ensure_thai_title(db.get_video(vid_id), None)
    assert db.get_video(vid_id).th_title == "ชื่อที่แก้เอง"
