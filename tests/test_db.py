from pathlib import Path

from backend.config import AppPaths, resolve_thai_font
from backend.db import Database
from backend.models import AppSettings, BlurBox, DouyinVideoMeta, Segment


def test_db_channel_video_segments_and_settings_roundtrip(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    db.init_db()

    ch_id = db.upsert_channel(
        name="Test Creator",
        profile_url="https://www.douyin.com/user/MS4wLjABAAAA_test",
        min_likes=50000,
        max_duration_sec=180,
    )
    assert len(db.list_channels()) == 1

    meta = DouyinVideoMeta(
        douyin_id="740000000001",
        title="Test clip",
        like_count=82000,
        duration_sec=45.0,
        cover_url="https://example.com/cover.jpg",
        video_url="https://example.com/video.mp4",
    )
    vid1 = db.upsert_video(meta, channel_id=ch_id)
    vid2 = db.upsert_video(meta, channel_id=ch_id)  # deduplicate by douyin_id
    assert vid1 == vid2
    assert db.get_video(vid1).status == "new"

    db.replace_segments(
        vid1,
        [Segment(index=0, start_sec=0.0, end_sec=2.5, zh_text="你好", th_text="สวัสดี")],
    )
    segs = db.get_segments(vid1)
    assert len(segs) == 1 and segs[0].th_text == "สวัสดี"

    settings = db.get_settings()
    assert settings.asr_provider == "faster_whisper"
    assert settings.tts_provider == "local"
    assert settings.default_blur_box == BlurBox()

    settings.ducking_db = -14.0
    db.save_settings(settings)
    assert db.get_settings().ducking_db == -14.0


def test_app_paths_and_thai_font(tmp_path: Path):
    paths = AppPaths(tmp_path)
    assert paths.db_path == tmp_path / "data" / "app.db"
    assert paths.raw_dir == tmp_path / "data" / "raw"
    assert paths.work_dir == tmp_path / "data" / "work"
    assert paths.outputs_dir == tmp_path / "data" / "outputs"

    paths.ensure_dirs()
    assert paths.raw_dir.is_dir()
    assert paths.work_dir.is_dir()
    assert paths.outputs_dir.is_dir()

    font = resolve_thai_font()
    assert isinstance(font, Path)
    assert font.exists()


def test_db_video_updates_jobs_filters_and_channel_lifecycle(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    db.init_db()

    ch1 = db.upsert_channel(
        name="Creator A",
        profile_url="https://www.douyin.com/user/A",
        min_likes=50000,
        max_duration_sec=180,
    )
    # Updating existing channel by profile_url preserves id and updates cursor
    ch1_updated = db.upsert_channel(
        name="Creator A Renamed",
        profile_url="https://www.douyin.com/user/A",
        min_likes=60000,
        max_duration_sec=120,
        next_cursor="1700000000",
        last_scanned_at="2026-12-16T00:00:00Z",
    )
    assert ch1 == ch1_updated
    channels = db.list_channels()
    assert len(channels) == 1
    assert channels[0].name == "Creator A Renamed"
    assert channels[0].next_cursor == "1700000000"
    assert channels[0].last_scanned_at == "2026-12-16T00:00:00Z"

    vid = db.upsert_video(
        DouyinVideoMeta(
            douyin_id="740000000002",
            title="Clip 2",
            like_count=100000,
            duration_sec=30.0,
        ),
        channel_id=ch1,
    )

    custom_blur = BlurBox(enabled=True, x_pct=0.1, y_pct=0.75, w_pct=0.8, h_pct=0.12)
    db.update_video_status(
        vid,
        "ready_for_review",
        raw_path="/tmp/raw.mp4",
        no_vocals_path="/tmp/no_vocals.wav",
        preview_frame_path="/tmp/frame.jpg",
        output_path="/tmp/out.mp4",
        blur_box=custom_blur,
        overflow_segment_ids=[1, 3],
    )
    video = db.get_video(vid)
    assert video is not None
    assert video.status == "ready_for_review"
    assert video.raw_path == "/tmp/raw.mp4"
    assert video.no_vocals_path == "/tmp/no_vocals.wav"
    assert video.preview_frame_path == "/tmp/frame.jpg"
    assert video.output_path == "/tmp/out.mp4"
    assert video.blur_box == custom_blur
    assert video.overflow_segment_ids == [1, 3]
    assert video.created_at and video.updated_at

    assert len(db.list_videos(channel_id=ch1, status="ready_for_review")) == 1
    assert len(db.list_videos(status="new")) == 0

    job_id = db.create_job(vid, "prepare")
    job = db.get_job(job_id)
    assert job is not None
    assert job.video_id == vid
    assert job.stage == "prepare"
    assert job.status == "queued"

    db.update_job(job_id, status="running", progress=50, step="transcribing")
    job = db.get_job(job_id)
    assert job.status == "running"
    assert job.progress == 50
    assert job.step == "transcribing"
    assert job.error is None

    db.update_job(job_id, status="failed", progress=50, step="transcribing", error="boom")
    job = db.get_job(job_id)
    assert job.status == "failed"
    assert job.error == "boom"

    assert db.get_job("nonexistent") is None
    assert db.get_video(99999) is None

    # Segments with overflow metadata
    db.replace_segments(
        vid,
        [
            Segment(
                index=0,
                start_sec=0.0,
                end_sec=2.0,
                zh_text="大家好",
                th_text="สวัสดีทุกคน",
                estimated_overflow=True,
                max_recommended_chars=18,
            )
        ],
    )
    segs = db.get_segments(vid)
    assert len(segs) == 1
    assert segs[0].estimated_overflow is True
    assert segs[0].max_recommended_chars == 18

    db.delete_channel(ch1)
    assert db.list_channels() == []


def test_app_settings_defaults():
    s = AppSettings()
    assert s.douyin_provider == "cookie"
    assert s.douyin_cookie == ""
    assert s.douyin_api_base_url == ""
    assert s.douyin_api_key == ""
    assert s.asr_provider == "faster_whisper"
    assert s.whisper_model == "medium"
    assert s.translation_provider == "local"
    assert s.tts_provider == "local"
    assert s.tts_voice == "Kanya"
    assert s.openai_api_key == ""
    assert s.gemini_api_key == ""
    assert s.elevenlabs_api_key == ""
    assert s.elevenlabs_voice_id == ""
    assert s.ducking_db == -12.0
    assert s.default_blur_box == BlurBox()
    assert s.auto_scan_interval_hours == 0


def test_upsert_video_uses_saved_default_blur_box_and_preserves_existing_edits(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    db.init_db()

    custom_default = BlurBox(enabled=False, x_pct=0.15, y_pct=0.6, w_pct=0.7, h_pct=0.2)
    settings = db.get_settings()
    settings.default_blur_box = custom_default
    db.save_settings(settings)

    meta = DouyinVideoMeta(
        douyin_id="740000000099",
        title="New clip",
        like_count=60000,
        duration_sec=25.0,
    )
    vid = db.upsert_video(meta)
    video = db.get_video(vid)
    assert video is not None
    assert video.blur_box == custom_default

    # Per-video edit must survive subsequent re-upserts (e.g. channel rescan)
    edited_blur = BlurBox(enabled=True, x_pct=0.02, y_pct=0.8, w_pct=0.95, h_pct=0.1)
    db.update_video_status(vid, "ready_for_review", blur_box=edited_blur)

    meta_updated = DouyinVideoMeta(
        douyin_id="740000000099",
        title="New clip updated",
        like_count=90000,
        duration_sec=25.0,
    )
    vid_again = db.upsert_video(meta_updated)
    assert vid_again == vid
    video_after = db.get_video(vid)
    assert video_after is not None
    assert video_after.blur_box == edited_blur
    assert video_after.like_count == 90000


def test_init_adds_thai_title_to_older_database(tmp_path):
    import sqlite3

    db = Database(tmp_path / "old.db")
    db.init_db()
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("ALTER TABLE videos DROP COLUMN th_title")
    vid = db.upsert_video(DouyinVideoMeta(douyin_id="1", title="菜", like_count=1, duration_sec=1))
    db.init_db()
    db.init_db()
    assert db.get_video(vid).th_title == ""
