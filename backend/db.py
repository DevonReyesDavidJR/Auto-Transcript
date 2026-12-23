from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import sqlite3
from typing import Any
import uuid

from backend.models import (
    AppSettings,
    BlurBox,
    CaptionBox,
    Channel,
    DouyinVideoMeta,
    JobState,
    ScreenNote,
    Segment,
    Video,
)

_VIDEO_UPDATE_COLUMNS = {
    "raw_path": "raw_path",
    "no_vocals_path": "no_vocals_path",
    "preview_frame_path": "preview_frame_path",
    "output_path": "output_path",
    "blur_box": "blur_box_json",
    "notes": "notes_json",
    "captions": "captions_json",
    "speech_subtitles": "speech_subtitles",
    "aspect": "aspect",
    "dub": "dub",
    "dub_voice": "dub_voice",
    "overflow_segment_ids": "overflow_segment_ids_json",
    "video_url": "video_url",
    "cover_url": "cover_url",
    "title": "title",
    "like_count": "like_count",
    "duration_sec": "duration_sec",
}

_NOT_DELETED = "douyin_id NOT IN (SELECT douyin_id FROM deleted_videos)"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            with conn:
                yield conn
        finally:
            conn.close()

    def init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path.touch(mode=0o600, exist_ok=True)
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS channels (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    profile_url TEXT NOT NULL UNIQUE,
                    min_likes INTEGER NOT NULL DEFAULT 50000,
                    max_duration_sec INTEGER NOT NULL DEFAULT 0,
                    next_cursor TEXT,
                    last_scanned_at TEXT
                );

                CREATE TABLE IF NOT EXISTS videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER REFERENCES channels(id) ON DELETE SET NULL,
                    douyin_id TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    like_count INTEGER NOT NULL DEFAULT 0,
                    duration_sec REAL NOT NULL DEFAULT 0.0,
                    cover_url TEXT NOT NULL DEFAULT '',
                    video_url TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'new',
                    raw_path TEXT,
                    no_vocals_path TEXT,
                    preview_frame_path TEXT,
                    output_path TEXT,
                    blur_box_json TEXT NOT NULL,
                    overflow_segment_ids_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS segments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    idx INTEGER NOT NULL,
                    start_sec REAL NOT NULL,
                    end_sec REAL NOT NULL,
                    zh_text TEXT NOT NULL,
                    th_text TEXT NOT NULL DEFAULT '',
                    estimated_overflow INTEGER NOT NULL DEFAULT 0,
                    max_recommended_chars INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(video_id, idx)
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    stage TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    progress INTEGER NOT NULL DEFAULT 0,
                    step TEXT NOT NULL DEFAULT '',
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS video_topics (
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    topic TEXT NOT NULL,
                    PRIMARY KEY(video_id, topic)
                );

                CREATE TABLE IF NOT EXISTS deleted_videos (
                    douyin_id TEXT PRIMARY KEY
                );
                """
            )
            existing = {row["name"] for row in conn.execute("PRAGMA table_info(videos)")}
            for column, spec in (
                ("th_title", "TEXT NOT NULL DEFAULT ''"),
                ("width", "INTEGER NOT NULL DEFAULT 0"),
                ("height", "INTEGER NOT NULL DEFAULT 0"),
                ("notes_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("captions_json", "TEXT"),
                ("speech_subtitles", "INTEGER NOT NULL DEFAULT 1"),
                ("subtitle_lang", "TEXT NOT NULL DEFAULT 'th'"),  # "th", "en" or "vi"; series episodes keep theirs
                ("aspect", "TEXT NOT NULL DEFAULT ''"),  # "", "9:16" or "original"
                ("dub", "INTEGER NOT NULL DEFAULT 0"),
                ("dub_voice", "TEXT NOT NULL DEFAULT ''"),
            ):
                if column not in existing:
                    conn.execute(f"ALTER TABLE videos ADD COLUMN {column} {spec}")

    def upsert_channel(
        self,
        name: str,
        profile_url: str,
        min_likes: int = 50000,
        max_duration_sec: int = 0,
        next_cursor: str | None = None,
        last_scanned_at: str | None = None,
    ) -> int:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO channels (name, profile_url, min_likes, max_duration_sec, next_cursor, last_scanned_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_url) DO UPDATE SET
                    name = excluded.name,
                    min_likes = excluded.min_likes,
                    max_duration_sec = excluded.max_duration_sec,
                    next_cursor = CASE WHEN excluded.min_likes != channels.min_likes
                                            OR excluded.max_duration_sec != channels.max_duration_sec
                                       THEN excluded.next_cursor
                                       ELSE COALESCE(excluded.next_cursor, channels.next_cursor) END,
                    last_scanned_at = COALESCE(excluded.last_scanned_at, channels.last_scanned_at)
                """,
                (name, profile_url, min_likes, max_duration_sec, next_cursor, last_scanned_at),
            )
            row = conn.execute(
                "SELECT id FROM channels WHERE profile_url = ?",
                (profile_url,),
            ).fetchone()
            return int(row["id"])

    def record_channel_scan(self, channel_id: int, next_cursor: str | None, scanned_at: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE channels SET next_cursor = ?, last_scanned_at = ? WHERE id = ?",
                (next_cursor, scanned_at, channel_id),
            )

    def list_channels(self) -> list[Channel]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM channels ORDER BY id ASC").fetchall()
        return [Channel(**dict(row)) for row in rows]

    def get_channel(self, channel_id: int) -> Channel | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM channels WHERE id = ?",
                (channel_id,),
            ).fetchone()
        return Channel(**dict(row)) if row else None

    def delete_channel(self, channel_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))

    def upsert_video(self, video: DouyinVideoMeta, channel_id: int | None = None, lang: str = "th") -> int:
        now = _utc_now()
        with self._connect() as conn:
            settings_row = conn.execute("SELECT payload_json FROM settings WHERE id = 1").fetchone()
            default_blur = (
                AppSettings.model_validate_json(settings_row["payload_json"]).default_blur_box
                if settings_row is not None
                else BlurBox()
            )
            default_blur_json = default_blur.model_dump_json()
            conn.execute(
                """
                INSERT INTO videos (
                    channel_id, douyin_id, title, like_count, duration_sec,
                    cover_url, video_url, width, height, status, blur_box_json,
                    overflow_segment_ids_json, created_at, updated_at, subtitle_lang
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, '[]', ?, ?, ?)
                ON CONFLICT(douyin_id) DO UPDATE SET
                    channel_id = COALESCE(videos.channel_id, excluded.channel_id),
                    title = excluded.title,
                    like_count = excluded.like_count,
                    duration_sec = excluded.duration_sec,
                    cover_url = CASE WHEN excluded.cover_url != '' THEN excluded.cover_url ELSE videos.cover_url END,
                    video_url = CASE WHEN excluded.video_url != '' THEN excluded.video_url ELSE videos.video_url END,
                    width = CASE WHEN excluded.width > 0 THEN excluded.width ELSE videos.width END,
                    height = CASE WHEN excluded.height > 0 THEN excluded.height ELSE videos.height END,
                    updated_at = excluded.updated_at
                """,
                (
                    channel_id,
                    video.douyin_id,
                    video.title,
                    video.like_count,
                    video.duration_sec,
                    video.cover_url,
                    video.video_url,
                    video.width,
                    video.height,
                    default_blur_json,
                    now,
                    now,
                    lang,
                ),
            )
            row = conn.execute(
                "SELECT id FROM videos WHERE douyin_id = ?",
                (video.douyin_id,),
            ).fetchone()
            return int(row["id"])

    def _row_to_video(self, row: sqlite3.Row) -> Video:
        return Video(
            id=row["id"],
            channel_id=row["channel_id"],
            douyin_id=row["douyin_id"],
            title=row["title"],
            th_title=row["th_title"],
            like_count=row["like_count"],
            duration_sec=row["duration_sec"],
            cover_url=row["cover_url"],
            video_url=row["video_url"],
            width=row["width"],
            height=row["height"],
            notes=json.loads(row["notes_json"]),
            captions=json.loads(row["captions_json"]) if row["captions_json"] else None,
            status=row["status"],
            raw_path=row["raw_path"],
            no_vocals_path=row["no_vocals_path"],
            preview_frame_path=row["preview_frame_path"],
            output_path=row["output_path"],
            blur_box=BlurBox.model_validate_json(row["blur_box_json"]),
            speech_subtitles=bool(row["speech_subtitles"]),
            subtitle_lang=row["subtitle_lang"],
            aspect=row["aspect"],
            dub=bool(row["dub"]),
            dub_voice=row["dub_voice"],
            overflow_segment_ids=json.loads(row["overflow_segment_ids_json"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def set_subtitle_lang(self, video_id: int, lang: str) -> None:
        """Switch a video's subtitle language; its title, in the old language, is cleared."""
        with self._connect() as conn:
            conn.execute("UPDATE videos SET subtitle_lang = ?, th_title = '', updated_at = ? WHERE id = ?",
                         (lang, _utc_now(), video_id))

    def in_series(self, douyin_id: str) -> bool:
        """Whether the video is an episode of a series (Series or Phim bộ), whose language it keeps."""
        with self._connect() as conn:
            try:
                return conn.execute("SELECT 1 FROM episodes WHERE douyin_id = ? LIMIT 1", (douyin_id,)).fetchone() is not None
            except sqlite3.OperationalError:
                return False  # no series made yet: the table does not exist

    def video_lang(self, douyin_id: str) -> str | None:
        """The subtitle language of a video already in the library, deleted or not; None if never added."""
        with self._connect() as conn:
            row = conn.execute("SELECT subtitle_lang FROM videos WHERE douyin_id = ?", (douyin_id,)).fetchone()
        return row["subtitle_lang"] if row else None

    def in_library(self) -> set[str]:
        """Douyin ids of the videos in Kho video now (deleted ones left out), in any language."""
        with self._connect() as conn:
            return {r[0] for r in conn.execute(f"SELECT douyin_id FROM videos WHERE {_NOT_DELETED}")}

    def list_videos(
        self,
        channel_id: int | None = None,
        status: str | None = None,
    ) -> list[Video]:
        clauses = [_NOT_DELETED]
        params: list[Any] = []
        if channel_id is not None:
            clauses.append("channel_id = ?")
            params.append(channel_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)

        query = "SELECT * FROM videos WHERE " + " AND ".join(clauses)
        query += " ORDER BY like_count DESC, id DESC"

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_video(row) for row in rows]

    def tag_video(self, video_id: int, topic: str) -> None:
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO video_topics VALUES (?, ?)", (video_id, topic))

    def video_topics(self) -> dict[int, set[str]]:
        topics: dict[int, set[str]] = {}
        with self._connect() as conn:
            for row in conn.execute("SELECT video_id, topic FROM video_topics"):
                topics.setdefault(row["video_id"], set()).add(row["topic"])
        return topics

    def get_video(self, video_id: int) -> Video | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT * FROM videos WHERE id = ? AND {_NOT_DELETED}",
                (video_id,),
            ).fetchone()
        return self._row_to_video(row) if row else None

    def delete_video(self, video_id: int) -> None:
        """Remember the Douyin id, so the next scan does not bring the video back."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO deleted_videos SELECT douyin_id FROM videos WHERE id = ?", (video_id,)
            )
            conn.execute("DELETE FROM videos WHERE id = ?", (video_id,))

    def restore_video(self, douyin_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM deleted_videos WHERE douyin_id = ?", (douyin_id,))

    def update_video_status(self, video_id: int, status: str, **fields: Any) -> None:
        assignments = ["status = ?", "updated_at = ?"]
        params: list[Any] = [status, _utc_now()]

        for key, value in fields.items():
            column = _VIDEO_UPDATE_COLUMNS.get(key)
            if column is None:
                raise ValueError(f"Unsupported video update field: {key}")
            if key == "blur_box":
                blur = value if isinstance(value, BlurBox) else BlurBox.model_validate(value)
                serialized = blur.model_dump_json()
            elif key in ("notes", "captions"):
                model = ScreenNote if key == "notes" else CaptionBox
                serialized = json.dumps([model.model_validate(n).model_dump() for n in value], ensure_ascii=False)
            elif key in ("speech_subtitles", "dub"):
                serialized = 1 if value else 0
            elif key == "overflow_segment_ids":
                serialized = json.dumps([int(i) for i in value])
            else:
                serialized = value
            assignments.append(f"{column} = ?")
            params.append(serialized)

        params.append(video_id)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE videos SET {', '.join(assignments)} WHERE id = ?",
                params,
            )

    def set_thai_title(self, video_id: int, title: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE videos SET th_title = ?, updated_at = ? WHERE id = ?",
                         (title, _utc_now(), video_id))

    def replace_segments(self, video_id: int, segments: list[Segment]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM segments WHERE video_id = ?", (video_id,))
            conn.executemany(
                """
                INSERT INTO segments (
                    video_id, idx, start_sec, end_sec, zh_text, th_text,
                    estimated_overflow, max_recommended_chars
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        video_id,
                        seg.index,
                        seg.start_sec,
                        seg.end_sec,
                        seg.zh_text,
                        seg.th_text,
                        int(seg.estimated_overflow),
                        seg.max_recommended_chars,
                    )
                    for seg in segments
                ],
            )

    def get_segments(self, video_id: int) -> list[Segment]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM segments WHERE video_id = ? ORDER BY idx ASC",
                (video_id,),
            ).fetchall()
        return [
            Segment(
                index=row["idx"],
                start_sec=row["start_sec"],
                end_sec=row["end_sec"],
                zh_text=row["zh_text"],
                th_text=row["th_text"],
                estimated_overflow=bool(row["estimated_overflow"]),
                max_recommended_chars=row["max_recommended_chars"],
            )
            for row in rows
        ]

    def create_job(self, video_id: int, stage: str) -> str:
        job_id = str(uuid.uuid4())
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (id, video_id, stage, status, progress, step, error, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', 0, '', NULL, ?, ?)
                """,
                (job_id, video_id, stage, now, now),
            )
        return job_id

    def update_job(
        self,
        job_id: str,
        status: str,
        progress: int,
        step: str,
        error: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, progress = ?, step = ?, error = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, progress, step, error, _utc_now(), job_id),
            )

    def get_job(self, job_id: str) -> JobState | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return JobState(**dict(row)) if row else None

    def get_latest_active_job(self, video_id: int) -> JobState | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE video_id = ? AND status IN ('queued', 'running')
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (video_id,),
            ).fetchone()
        return JobState(**dict(row)) if row else None

    def has_active_jobs(self) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM jobs WHERE status IN ('queued', 'running') LIMIT 1"
            ).fetchone()
        return row is not None

    def recover_stale_jobs(self) -> int:
        """Reset jobs/videos orphaned by a server restart so they are never stuck forever."""
        now = _utc_now()
        with self._connect() as conn:
            stale_rows = conn.execute(
                "SELECT id, video_id FROM jobs WHERE status IN ('queued', 'running')"
            ).fetchall()
            if stale_rows:
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'failed',
                        error = 'Server restarted while job was running',
                        updated_at = ?
                    WHERE status IN ('queued', 'running')
                    """,
                    (now,),
                )
            stuck_videos = conn.execute(
                "SELECT id FROM videos WHERE status IN ('preparing', 'rendering')"
            ).fetchall()
            for vrow in stuck_videos:
                vid = int(vrow["id"])
                has_segs = conn.execute(
                    "SELECT 1 FROM segments WHERE video_id = ? LIMIT 1", (vid,)
                ).fetchone()
                next_status = "review_ready" if has_segs else "new"
                conn.execute(
                    "UPDATE videos SET status = ?, updated_at = ? WHERE id = ?",
                    (next_status, now, vid),
                )
            return len(stale_rows) + len(stuck_videos)

    def get_settings(self) -> AppSettings:
        with self._connect() as conn:
            row = conn.execute("SELECT payload_json FROM settings WHERE id = 1").fetchone()
        if row is None:
            default_tp = "local" if platform.system() == "Darwin" else "google_free"
            return AppSettings(translation_provider=default_tp)
        settings = AppSettings.model_validate_json(row["payload_json"])
        # Keep a hosted translator only while its API key is present; otherwise fall back to local (Mac) or google_free (Windows).
        fallback_tp = "local" if platform.system() == "Darwin" else "google_free"
        tp = settings.translation_provider
        if tp == "gemini" and not settings.gemini_api_key.strip():
            tp = fallback_tp
        elif tp == "openai" and not settings.openai_api_key.strip():
            tp = fallback_tp
        elif tp == "local" and platform.system() != "Darwin":
            tp = "google_free"
        elif tp not in ("local", "gemini", "openai", "google_free", "ollama"):
            tp = fallback_tp
        return settings.model_copy(update={
            "asr_provider": "faster_whisper",
            "translation_provider": tp,
        })

    def save_settings(self, settings: AppSettings) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (id, payload_json, updated_at)
                VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (settings.model_dump_json(), _utc_now()),
            )
