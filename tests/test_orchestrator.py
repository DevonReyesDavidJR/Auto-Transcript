import errno
from pathlib import Path
import subprocess
from unittest.mock import MagicMock

import pytest

from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta, ScreenNote, Segment
from backend.pipeline.orchestrator import PipelineOrchestrator, _job_error


@pytest.fixture(autouse=True)
def _no_local_model(monkeypatch):
    translator = MagicMock()
    translator.translate_segments.side_effect = ValueError("no model in tests")
    translator.shorten.side_effect = lambda seg, attempt, limit: seg.th_text
    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider", lambda s: translator)
    monkeypatch.setattr("backend.pipeline.orchestrator.shutil.disk_usage", lambda p: MagicMock(free=10**12))
    monkeypatch.setattr("backend.pipeline.orchestrator.scan_screen", lambda *a, **k: ([], []))
    import backend.pipeline.orchestrator as orchestrator
    # No burned-in subtitles unless a test says so: the picture reads as whatever scan_screen returns.
    monkeypatch.setattr(orchestrator, "read_screen", lambda raw, segs, judge=None: (
        *orchestrator.scan_screen(raw, segs, judge=judge), []))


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


def test_render_subtitle_only_does_not_block_long_thai_lines(
    tmp_path: Path, monkeypatch
):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=4.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"fake")
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw))
    long_th = "วันนี้เราจะมาทำอาหารจีนสูตรต้นตำรับที่หอมอร่อยและทำง่ายมากที่บ้านกันครับ"
    db.replace_segments(
        vid_id,
        [Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="今天我们做一道地道的家常菜", th_text=long_th)],
    )

    def _fake_png(text, output_path, frame_width, font_path, font_size=48, color=None):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"png")
        return output_path

    render_mock = MagicMock()
    monkeypatch.setattr("backend.pipeline.orchestrator.render_subtitle_png", _fake_png)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", render_mock)

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id)

    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "exported"
    assert video.overflow_segment_ids == []
    assert db.get_segments(vid_id)[0].th_text == long_th
    render_mock.assert_called_once()
    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "completed"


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

    fake_asr = MagicMock()
    fake_asr.transcribe.return_value = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好世界"),
        Segment(index=1, start_sec=2.5, end_sec=5.0, zh_text="欢迎观看"),
    ]

    fake_translator = MagicMock()
    fake_translator.translate_segments.side_effect = lambda segs: [
        seg.model_copy(update={"th_text": f"แปลประโยคที่ {seg.index} ครับ."}) for seg in segs
    ]

    monkeypatch.setattr(
        "backend.pipeline.orchestrator.get_douyin_provider", lambda s: fake_douyin
    )
    monkeypatch.setattr(
        "backend.pipeline.orchestrator.extract_preview_frame", _fake_preview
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
    assert video.preview_frame_path is not None and Path(video.preview_frame_path).is_file()
    fake_asr.transcribe.assert_called_once_with(Path(video.raw_path))

    assert video.th_title == "แปลประโยคที่ 0 ครับ."

    segments = db.get_segments(vid_id)
    assert len(segments) == 2
    assert segments[0].th_text == "แปลประโยคที่ 0 ครับ"
    assert segments[0].estimated_overflow is False

    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "completed"
    assert job.progress == 100
    assert job.error is None
    assert "Mất " in job.step and "nhận dạng" in job.step and "dịch" in job.step


def test_render_video_happy_path(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"fake")
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw))
    db.replace_segments(
        vid_id,
        [
            Segment(index=0, start_sec=0.0, end_sec=2.8, zh_text="你好", th_text="สวัสดี"),
            Segment(index=1, start_sec=2.5, end_sec=5.0, zh_text="谢谢", th_text="ขอบคุณ"),
        ],
    )

    def _fake_png(text, output_path, frame_width, font_path, font_size=48, color=None):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"png")
        return output_path

    render_calls: list[dict] = []

    def _fake_render(
        raw_video,
        segments,
        subtitle_pngs,
        output_mp4,
        sub_y_pct=0.75,
        output_resolution="original",
        note_pngs=None,
        blur_masks=None,
        vertical=True,
        dub_track=None,
        duck_ranges=None,
    ):
        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        output_mp4.write_bytes(b"mp4")
        render_calls.append({"subtitle_pngs": subtitle_pngs, "output_mp4": output_mp4, "vertical": vertical})
        return output_mp4

    monkeypatch.setattr("backend.pipeline.orchestrator.render_subtitle_png", _fake_png)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", _fake_render)

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id)

    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "exported"
    assert video.output_path is not None and Path(video.output_path).is_file()
    assert video.overflow_segment_ids == []

    # The final video and its subtitles, nothing left over from the work.
    assert sorted(f.name for f in paths.outputs_dir.iterdir()) == ["999_thai.mp4", "999_thai.srt"]
    assert (paths.outputs_dir / "999_thai.srt").read_text(encoding="utf-8") == (
        "1\n00:00:00,000 --> 00:00:02,500\nสวัสดี\n\n2\n00:00:02,500 --> 00:00:05,000\nขอบคุณ\n")

    assert len(render_calls) == 1 and render_calls[0]["vertical"] is True  # a Thai Short
    # Overlapping end_sec (2.8) is clamped to next segment start_sec (2.5)
    assert render_calls[0]["subtitle_pngs"][0][1:] == (0.0, 2.5)
    assert render_calls[0]["subtitle_pngs"][1][1:] == (2.5, 5.0)

    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "completed"
    assert job.progress == 100
    assert "Mất " in job.step and "dựng video" in job.step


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
    raw.write_bytes(b"fake")
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw))
    db.replace_segments(
        vid_id,
        [Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="你好", th_text="สวัสดี")],
    )

    def _fake_png(text, output_path, frame_width, font_path, font_size=48, color=None):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"png")
        return output_path

    render_mock = MagicMock(side_effect=RuntimeError("ffmpeg encoder failed"))
    monkeypatch.setattr("backend.pipeline.orchestrator.render_subtitle_png", _fake_png)
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", render_mock)

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id)

    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "failed"
    assert job.error is not None and "ffmpeg encoder failed" in job.error
    video = db.get_video(vid_id)
    assert video is not None
    assert video.status == "error"


def test_thai_title_is_cleaned_limited_and_names_the_export(tmp_path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path)
    translator = MagicMock()
    translator.translate_segments.side_effect = lambda segs: [
        segs[0].model_copy(update={"th_text": "หมู/ไก่?: " + "อร่อย " * 30})]
    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider", lambda s: translator)
    orch = PipelineOrchestrator(db, paths)
    video = db.get_video(vid_id).model_copy(update={"title": "好吃的猪肉 #美食 #热门"})
    orch._ensure_thai_title(video, None)
    assert translator.translate_segments.call_args.args[0][0].zh_text == "好吃的猪肉"
    saved = db.get_video(vid_id)
    assert len(saved.th_title) <= 100 and saved.th_title.endswith("อร่อย")
    stem = orch._output_stem(vid_id)
    assert stem.startswith("หมู ไก่ อร่อย") and stem.endswith("อร่อย")
    assert len(stem.encode()) <= 200  # Thai is 3 bytes a letter; names stop at 255 bytes on most disks

    (paths.outputs_dir / f"{stem}.mp4").touch()
    assert orch._output_stem(vid_id) == f"{stem} 999"  # another video's export is never overwritten
    db.update_video_status(vid_id, "exported", output_path=str(paths.outputs_dir / f"{stem}.mp4"))
    assert orch._output_stem(vid_id) == stem

    db.set_thai_title(vid_id, "ชื่อที่แก้เอง")
    orch._ensure_thai_title(db.get_video(vid_id), None)
    assert db.get_video(vid_id).th_title == "ชื่อที่แก้เอง"


def test_render_refuses_to_start_without_enough_disk(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=1931.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"fake")
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw))
    db.save_settings(db.get_settings().model_copy(update={"output_resolution": "2160p"}))
    monkeypatch.setattr("backend.pipeline.orchestrator.shutil.disk_usage", lambda p: MagicMock(free=3 * 10**9))
    render_mock = MagicMock()
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", render_mock)

    job_id = db.create_job(vid_id, "render")
    PipelineOrchestrator(db, paths).render_video(vid_id, job_id)

    assert "Không đủ dung lượng" in db.get_job(job_id).error
    render_mock.assert_not_called()


def test_job_error_is_readable_for_failed_commands():
    cmd = ["ffmpeg", "-i", "x" * 5000]
    assert "Ổ đĩa đã đầy" in _job_error(subprocess.CalledProcessError(228, cmd))
    assert "Ổ đĩa đã đầy" in _job_error(OSError(errno.ENOSPC, "No space left on device"))
    message = _job_error(subprocess.CalledProcessError(1, cmd, stderr="banner\nInvalid data"))
    assert "Invalid data" in message and "xxx" not in message


def test_retranslate_replaces_thai_and_keeps_old_subtitles_on_failure(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path)
    db.replace_segments(vid_id, [Segment(index=0, start_sec=0.0, end_sec=3.0, zh_text="你好", th_text="เก่า")])
    db.update_video_status(vid_id, "exported")
    orch = PipelineOrchestrator(db, paths)

    failed = db.create_job(vid_id, "translate")
    orch.retranslate_video(vid_id, failed)  # The autouse translator raises.
    assert db.get_job(failed).status == "failed"
    assert db.get_video(vid_id).status == "exported"
    assert db.get_segments(vid_id)[0].th_text == "เก่า"

    translator = MagicMock()
    translator.translate_segments.side_effect = lambda segs: [s.model_copy(update={"th_text": "ใหม่"}) for s in segs]
    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider", lambda s: translator)
    done = db.create_job(vid_id, "translate")
    orch.retranslate_video(vid_id, done)
    assert db.get_job(done).status == "completed"
    assert db.get_video(vid_id).status == "review_ready"
    segment = db.get_segments(vid_id)[0]
    assert (segment.zh_text, segment.th_text) == ("你好", "ใหม่")


def test_untranslatable_note_does_not_cost_the_others(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"fake")
    db.update_video_status(vid_id, "exported", raw_path=str(raw))
    notes = [ScreenNote(start_sec=i, end_sec=i + 2, zh_text=zh) for i, zh in enumerate(("面馆", "坏字"))]
    monkeypatch.setattr("backend.pipeline.orchestrator.scan_screen", lambda *a, **k: ([], notes))

    def translate(segs):
        if any(s.zh_text == "坏字" for s in segs):
            raise ValueError("suspect")
        return [s.model_copy(update={"th_text": "ร้านบะหมี่"}) for s in segs]

    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider",
                        lambda s: MagicMock(translate_segments=translate))
    job_id = db.create_job(vid_id, "screen")
    PipelineOrchestrator(db, paths).scan_video_screen(vid_id, job_id)
    video = db.get_video(vid_id)
    assert db.get_job(job_id).status == "completed" and video.status == "exported"
    assert [n.th_text for n in video.notes] == ["ร้านบะหมี่", ""]


def test_prepare_silent_video_subtitles_its_burned_in_captions(tmp_path: Path, monkeypatch):
    """ASMR: no speech, so the captions read off the picture become the subtitles, and are blurred."""
    from backend.models import CaptionBox
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"raw")
    db.update_video_status(vid_id, "new", raw_path=str(raw))
    box = CaptionBox(start_sec=0, end_sec=4, x_pct=0.2, y_pct=0.8, w_pct=0.6, h_pct=0.05)
    scans = []

    def _scan(raw_path, segs, judge=None):
        scans.append(segs)
        return [box], [ScreenNote(start_sec=0.0, end_sec=2.0, zh_text="黑虎虾去头", kind="caption"),
                       ScreenNote(start_sec=2.0, end_sec=4.0, zh_text="加少许黑胡椒", kind="caption")]

    translator = MagicMock()
    translator.translate_segments.side_effect = lambda segs: [s.model_copy(update={"th_text": "ไทย"}) for s in segs]
    monkeypatch.setattr("backend.pipeline.orchestrator.scan_screen", _scan)
    monkeypatch.setattr("backend.pipeline.orchestrator.get_asr_provider", lambda s: MagicMock(transcribe=lambda p: [
        Segment(index=0, start_sec=1, end_sec=2, zh_text="嗯"), Segment(index=1, start_sec=3, end_sec=4, zh_text="the。")]))
    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider", lambda s: translator)
    monkeypatch.setattr("backend.pipeline.orchestrator.extract_preview_frame", lambda *a, **k: (1080, 1920))

    job_id = db.create_job(vid_id, "prepare")
    PipelineOrchestrator(db, paths).prepare_video(vid_id, job_id)

    assert db.get_job(job_id).status == "completed", db.get_job(job_id).error
    assert [(s.start_sec, s.zh_text) for s in db.get_segments(vid_id)] == [(0.0, "黑虎虾去头"), (2.0, "加少许黑胡椒")]
    video = db.get_video(vid_id)
    assert video.captions == [box] and video.notes == []  # not repeated as notes
    assert scans == [[]]  # read the picture once


def test_music_only_video_burns_the_captions_thai_and_no_lyrics(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"fake")
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw), speech_subtitles=False, captions=[],
                           notes=[ScreenNote(start_sec=1, end_sec=3, zh_text="蒜末小米辣", th_text="กระเทียมสับ",
                                             kind="caption", y_pct=0.22, color="#F7E912")])
    db.replace_segments(vid_id, [Segment(index=0, start_sec=0, end_sec=6, zh_text="不要想", th_text="ไม่ต้องคิดเลย")])
    drawn: list[tuple[str, str | None]] = []

    def _fake_png(text, output_path, frame_width, font_path, font_size=48, color=None):
        drawn.append((text, color))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"png")
        return output_path

    monkeypatch.setattr("backend.pipeline.orchestrator.render_subtitle_png", _fake_png)
    monkeypatch.setattr("backend.pipeline.orchestrator.compose_note_strips", lambda *a, **k: [])
    render_mock = MagicMock()
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", render_mock)

    PipelineOrchestrator(db, paths).render_video(vid_id, db.create_job(vid_id, "render"))

    assert drawn == [("กระเทียมสับ", "#F7E912")]
    assert render_mock.call_args.kwargs["subtitle_pngs"] == []


def test_text_is_redrawn_at_its_size_and_low_text_moves_above_speech(tmp_path: Path, monkeypatch):
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"fake")
    small = ScreenNote(start_sec=0, end_sec=2, zh_text="抖掉多余的淀粉", th_text="เคาะแป้งออก", kind="caption",
                       x_pct=0.8, y_pct=0.45, size=0.016, w_pct=0.2)
    low = ScreenNote(start_sec=3, end_sec=5, zh_text="出锅", th_text="ตักขึ้น", kind="caption", y_pct=0.85, size=0.07)
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw), captions=[], notes=[small, low])
    db.replace_segments(vid_id, [Segment(index=0, start_sec=4, end_sec=6, zh_text="好吃", th_text="อร่อย")])
    sizes: dict[str, int] = {}

    def _fake_png(text, output_path, frame_width, font_path, font_size=48, color=None):
        sizes[text] = font_size
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"png")
        return output_path

    placed = []
    monkeypatch.setattr("backend.pipeline.orchestrator.render_subtitle_png", _fake_png)
    monkeypatch.setattr("backend.pipeline.orchestrator.compose_note_strips", lambda notes, *a, **k: placed.extend(notes) or [])
    monkeypatch.setattr("backend.pipeline.orchestrator.render_shorts_video", MagicMock())

    PipelineOrchestrator(db, paths).render_video(vid_id, db.create_job(vid_id, "render"))

    assert sizes["เคาะแป้งออก"] < sizes["อร่อย"] <= sizes["ตักขึ้น"]  # about the size of what it replaces
    assert [n.y_pct for n in placed] == [0.45, pytest.approx(0.56)]  # out of the speaking subtitle's way


def _prepare_with_scan(tmp_path, monkeypatch, notes, *, automatic=False):
    from backend.models import CaptionBox
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"raw")
    db.update_video_status(vid_id, "new", raw_path=str(raw))
    box = CaptionBox(start_sec=0, end_sec=4, x_pct=0.2, y_pct=0.3, w_pct=0.6, h_pct=0.05)
    translator = MagicMock()
    translator.translate_segments.side_effect = lambda segs: [s.model_copy(update={"th_text": "ไทย"}) for s in segs]
    monkeypatch.setattr("backend.pipeline.orchestrator.scan_screen", lambda *a, **k: ([box], notes))
    monkeypatch.setattr("backend.pipeline.orchestrator.get_asr_provider", lambda s: MagicMock(transcribe=lambda p: [
        Segment(index=0, start_sec=0, end_sec=2, zh_text="今天做菜")]))
    monkeypatch.setattr("backend.pipeline.orchestrator.get_translation_provider", lambda s: translator)
    monkeypatch.setattr("backend.pipeline.orchestrator.extract_preview_frame", lambda *a, **k: (1080, 1920))
    monkeypatch.setattr("backend.pipeline.orchestrator.probe_media_duration", lambda p: 6.0)
    job_id = db.create_job(vid_id, "prepare")
    PipelineOrchestrator(db, paths).prepare_video(vid_id, job_id, automatic=automatic)
    return db, vid_id, job_id


def test_series_prepare_now_stores_onscreen_thai(tmp_path: Path, monkeypatch):
    note = ScreenNote(start_sec=0, end_sec=2, zh_text="加盐", kind="caption")
    db, vid_id, job_id = _prepare_with_scan(tmp_path, monkeypatch, [note], automatic=True)
    assert db.get_job(job_id).status == "completed", db.get_job(job_id).error
    assert [n.th_text for n in db.get_video(vid_id).notes] == ["ไทย"]


def test_judge_unavailable_is_reported_not_fatal(tmp_path: Path, monkeypatch):
    from backend.pipeline.vision_judge import VisionJudge

    def unavailable(self):
        self.message = "Bỏ qua AI: không kết nối được Ollama. Hãy mở Ollama."
        return False

    monkeypatch.setattr(VisionJudge, "available", unavailable)
    db, vid_id, job_id = _prepare_with_scan(tmp_path, monkeypatch, [])
    job = db.get_job(job_id)
    assert job.status == "completed" and "Bỏ qua AI" in job.step


def test_stopwatch_names_each_stage_and_the_total():
    from backend.pipeline.orchestrator import Stopwatch
    ticks = iter([0, 20, 80, 85, 200])
    watch = Stopwatch(clock=lambda: next(ticks))
    watch.lap("tải")
    watch.lap("nhận dạng")
    watch.lap("dịch")
    watch.lap("quét chữ")
    assert watch.summary() == "Mất 3:20 (tải 0:20, nhận dạng 1:00, dịch 0:05, quét chữ 1:55)"


def test_prepare_takes_the_burned_in_subtitles_over_what_the_speech_recogniser_heard(tmp_path: Path, monkeypatch):
    import backend.pipeline.orchestrator as orchestrator
    from backend.models import CaptionBox
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"raw")
    db.update_video_status(vid_id, "new", raw_path=str(raw))
    box = CaptionBox(start_sec=0, end_sec=4, x_pct=0.2, y_pct=0.8, w_pct=0.6, h_pct=0.05)
    shown = [Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="我叫林雨"),
             Segment(index=1, start_sec=2.0, end_sec=4.0, zh_text="我遇见了我的室友")]
    reads, sent = [], []

    def _read(raw_path, segs, judge=None):
        reads.append([s.zh_text for s in segs])
        return [box], [], shown

    def _translate(segs):
        sent.append([s.zh_text for s in segs])
        return [s.model_copy(update={"th_text": "en"}) for s in segs]

    monkeypatch.setattr(orchestrator, "read_screen", _read)
    monkeypatch.setattr(orchestrator, "scan_screen", lambda *a, **k: pytest.fail("the picture is read once"))
    monkeypatch.setattr(orchestrator, "get_asr_provider", lambda s: MagicMock(transcribe=lambda p: [
        Segment(index=0, start_sec=0.3, end_sec=3.9, zh_text="我叫林雨我遇见了我的浴室有")]))
    monkeypatch.setattr(orchestrator, "get_translation_provider", lambda s: MagicMock(translate_segments=_translate))
    monkeypatch.setattr(orchestrator, "extract_preview_frame", lambda *a, **k: (1080, 1920))

    job_id = db.create_job(vid_id, "prepare")
    PipelineOrchestrator(db, paths).prepare_video(vid_id, job_id)

    assert db.get_job(job_id).status == "completed", db.get_job(job_id).error
    assert reads == [["我叫林雨我遇见了我的浴室有"]]
    assert sent[0] == ["我叫林雨", "我遇见了我的室友"]
    assert [(s.start_sec, s.end_sec, s.zh_text) for s in db.get_segments(vid_id)] == [
        (0.0, 2.0, "我叫林雨"), (2.0, 4.0, "我遇见了我的室友")]
    assert db.get_video(vid_id).captions == [box]


def test_prepare_keeps_the_speech_when_the_picture_cannot_be_read(tmp_path: Path, monkeypatch):
    import backend.pipeline.orchestrator as orchestrator
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"raw")
    db.update_video_status(vid_id, "new", raw_path=str(raw))

    def _broken(*a, **k):
        raise RuntimeError("ocr missing")

    monkeypatch.setattr(orchestrator, "read_screen", _broken)
    monkeypatch.setattr(orchestrator, "get_asr_provider", lambda s: MagicMock(transcribe=lambda p: [
        Segment(index=0, start_sec=0.3, end_sec=3.9, zh_text="我叫林雨")]))
    monkeypatch.setattr(orchestrator, "get_translation_provider", lambda s: MagicMock(
        translate_segments=lambda segs: [s.model_copy(update={"th_text": "en"}) for s in segs]))
    monkeypatch.setattr(orchestrator, "extract_preview_frame", lambda *a, **k: (1080, 1920))

    job_id = db.create_job(vid_id, "prepare")
    PipelineOrchestrator(db, paths).prepare_video(vid_id, job_id)
    assert db.get_job(job_id).status == "completed", db.get_job(job_id).error
    assert [s.zh_text for s in db.get_segments(vid_id)] == ["我叫林雨"]


def test_render_puts_a_frosted_card_behind_each_subtitle_when_asked(tmp_path: Path, monkeypatch):
    import backend.pipeline.orchestrator as orchestrator
    paths, db, vid_id = _setup_db_and_video(tmp_path, duration_sec=6.0)
    raw = paths.raw_dir / "999.mp4"
    raw.write_bytes(b"fake")
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw))
    db.replace_segments(vid_id, [Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好", th_text="สวัสดี")])
    db.save_settings(db.get_settings().model_copy(update={"subtitle_glass": 64, "subtitle_glass_blur": 28}))

    def _png(text, output_path, frame_width, font_path, font_size=48, color=None):
        from PIL import Image
        output_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (200, 60), (255, 255, 255, 255)).save(output_path)
        return output_path

    seen = {}

    def _render(**kwargs):
        seen.update(kwargs)
        kwargs["output_mp4"].write_bytes(b"mp4")
        return kwargs["output_mp4"]

    monkeypatch.setattr(orchestrator, "render_subtitle_png", _png)
    monkeypatch.setattr(orchestrator, "render_shorts_video", _render)
    job_id = db.create_job(vid_id, "render")
    PipelineOrchestrator(db, paths).render_video(vid_id, job_id)
    assert db.get_job(job_id).status == "completed", db.get_job(job_id).error
    (mask, start, end), = seen["glass_masks"]
    assert (start, end, seen["glass_blur"]) == (0.0, 2.0, 28) and mask.is_file()
