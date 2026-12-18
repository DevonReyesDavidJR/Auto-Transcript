"""Nhạc Trung: search Douyin for recent live and AI music, keep the results, download them as 16:9."""
import json
import logging
import os
from pathlib import Path
import shutil
from threading import Lock
import time
from typing import Literal

from pydantic import BaseModel, Field

from backend.config import export_dir
from backend.models import DouyinVideoMeta
from backend.music import first_link, music_name, safe_filename, unique_path
from backend.pipeline.video import _probe_video_dimensions, pad_to_landscape
from backend.providers.douyin import get_douyin_provider
from backend.providers.douyin.base import DouyinFetchError
from backend.providers.douyin.base import DouyinVerificationRequired

DEFAULT_KEYWORDS = ["现场", "演唱会", "live现场", "翻唱现场", "乐队现场", "音乐节", "热歌", "新歌", "AI翻唱", "AI歌曲", "AI音乐"]
FOLDER = "Nhạc Trung"
_DAY = 86400


class MusicFilter(BaseModel):
    keywords: list[str] = Field(default_factory=lambda: list(DEFAULT_KEYWORDS))
    days: Literal[7, 30] = 7
    min_likes: int = Field(default=10000, ge=0)
    min_duration_sec: int = Field(default=60, ge=0)
    max_duration_sec: int = Field(default=900, ge=0)  # 0 = no limit


class MusicItem(BaseModel):
    douyin_id: str
    name: str
    title: str
    author: str
    cover_url: str
    likes: int
    duration_sec: float
    width: int
    height: int
    create_time: int
    landscape: bool
    status: str
    path: str = ""
    error: str = ""
    downloaded_bytes: int = 0  # while downloading: bytes so far, of total_bytes, at speed_bps
    total_bytes: int = 0
    speed_bps: float = 0


class MusicStatus(BaseModel):
    filter: MusicFilter
    scanning: bool
    downloading: bool
    message: str
    needs_verification: bool
    items: list[MusicItem]
    folder: str


class MusicService:
    def __init__(self, db, paths, studio, queue, now=time.time, provider=None):
        self.db, self.paths, self.studio, self.queue, self.now = db, paths, studio, queue, now
        # Kho video's downloader: the link the search found, then a fresh one, then yt-dlp, with the cookie.
        # The public share page offers many videos only with a watermark.
        self.provider = provider or (lambda: get_douyin_provider(self.db.get_settings()))
        self._run_lock, self._download_lock = Lock(), Lock()
        self._progress: dict[str, tuple[int, int, float]] = {}  # douyin id -> (bytes, total, bytes/s)
        with self.db._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS music_videos (
                    douyin_id TEXT PRIMARY KEY, meta TEXT NOT NULL, keyword TEXT NOT NULL, name TEXT NOT NULL,
                    found_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'new', path TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '', width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0
                )""")
            if "pasted" not in {r[1] for r in conn.execute("PRAGMA table_info(music_videos)")}:
                # A pasted link stays on the page whatever the search filter says.
                conn.execute("ALTER TABLE music_videos ADD COLUMN pasted INTEGER NOT NULL DEFAULT 0")
            # A download cut short by closing the app is offered again.
            conn.execute("UPDATE music_videos SET status='new' WHERE status IN ('queued','downloading','converting')")

    # Filter -----------------------------------------------------------------------------------------
    def filter(self) -> MusicFilter:
        raw = self.studio.store.state().get("music_filter")
        return MusicFilter.model_validate_json(raw) if raw else MusicFilter()

    def save(self, flt: MusicFilter) -> None:
        self.studio.store.set(music_filter=flt.model_dump_json())

    def folder(self) -> Path:
        return export_dir(self.paths, self.db.get_settings()) / FOLDER

    # Results ----------------------------------------------------------------------------------------
    def _rows(self) -> list:
        with self.db._connect() as conn:
            return conn.execute("SELECT * FROM music_videos").fetchall()

    def _item(self, row) -> MusicItem:
        meta = DouyinVideoMeta.model_validate_json(row["meta"])
        width, height = row["width"] or meta.width, row["height"] or meta.height
        return MusicItem(
            douyin_id=row["douyin_id"], name=row["name"], title=meta.title, author=meta.author,
            cover_url=meta.cover_url, likes=meta.like_count, duration_sec=meta.duration_sec,
            width=width, height=height, create_time=meta.create_time,
            landscape=width > height > 0, status=row["status"], path=row["path"], error=row["error"],
            **dict(zip(("downloaded_bytes", "total_bytes", "speed_bps"),
                       self._progress.get(row["douyin_id"], (0, 0, 0.0)))),
        )

    def status(self, show_downloaded: bool = False) -> MusicStatus:
        flt = self.filter()
        rows = self._rows()
        # Results from earlier runs follow today's filter: too old by now, or the filter got stricter.
        rows = [r for r in rows if r["status"] not in ("new", "error") or r["pasted"]
                or self._reject(DouyinVideoMeta.model_validate_json(r["meta"]), flt) is None]
        items = [self._item(r) for r in rows]
        items = [i for i in items if show_downloaded or i.status != "done"]
        items.sort(key=lambda i: (not i.landscape, -i.likes))
        state = self.studio.store.state()
        return MusicStatus(
            filter=flt, scanning=self._run_lock.locked(), downloading=self._download_lock.locked(),
            message=state.get("music_message", ""), needs_verification=state.get("music_verify") == "1",
            items=items, folder=str(self.folder()),
        )

    def rename(self, douyin_id: str, name: str) -> MusicItem:
        name = name.strip()
        if not name:
            raise ValueError("Tên không được để trống.")
        with self.db._connect() as conn:
            conn.execute("UPDATE music_videos SET name=? WHERE douyin_id=?", (name, douyin_id))
            row = conn.execute("SELECT * FROM music_videos WHERE douyin_id=?", (douyin_id,)).fetchone()
        if row is None:
            raise KeyError(douyin_id)
        return self._item(row)

    def add_link(self, text: str) -> MusicItem:
        """One video from a pasted link, as a card to download like the searched ones."""
        link = first_link(text)  # a paste without a link is refused before Douyin is asked
        meta = self.provider().fetch_single_video(link)
        with self.db._connect() as conn:
            conn.execute("""
                INSERT INTO music_videos(douyin_id, meta, keyword, name, found_at, pasted) VALUES (?,?,?,?,?,1)
                ON CONFLICT(douyin_id) DO UPDATE SET meta=excluded.meta, pasted=1""",
                (meta.douyin_id, meta.model_dump_json(), "", music_name(meta, ""), self.now()))
            row = conn.execute("SELECT * FROM music_videos WHERE douyin_id=?", (meta.douyin_id,)).fetchone()
        return self._item(row)

    # Search -----------------------------------------------------------------------------------------
    def run(self, interactive: bool = False) -> None:
        if not self._run_lock.acquire(blocking=False):
            return
        try:
            flt = self.filter()
            self.studio.store.set(music_message="Đang tìm…", music_verify="0")
            verify, parts = False, []
            try:
                found, missed, problem = self.studio.source(interactive).search_many(flt.keywords, flt.days)
                verify = bool(problem) and bool(missed) and "xác minh" in problem
                parts = [self._keep(found, flt)]
                if problem:
                    parts.append(problem)
                if missed:
                    parts.append("Chưa tìm: " + ", ".join(missed) + ".")
            except DouyinVerificationRequired as exc:
                verify, parts = True, [str(exc)]
            except Exception as exc:
                logging.getLogger(__name__).exception("Music search failed")
                parts = [str(exc) or "Tìm thất bại."]
            self.studio.store.set(music_message=" ".join(parts), music_verify="1" if verify else "0")
        finally:
            self._run_lock.release()

    def _reject(self, meta: DouyinVideoMeta, flt: MusicFilter) -> str | None:
        """Why the filter turns this video away ("old", "likes", "length"), or None if it passes."""
        if meta.create_time and meta.create_time < self.now() - flt.days * _DAY:
            return "old"
        if meta.like_count < flt.min_likes:
            return "likes"
        if meta.duration_sec < flt.min_duration_sec or (
                flt.max_duration_sec and meta.duration_sec > flt.max_duration_sec):
            return "length"
        return None

    def _keep(self, found: dict[str, list[DouyinVideoMeta]], flt: MusicFilter) -> str:
        old = few = length = done = kept = 0
        known = {r["douyin_id"]: r["status"] for r in self._rows()}
        seen: set[str] = set()
        with self.db._connect() as conn:
            for keyword, metas in found.items():
                for meta in metas:
                    if meta.douyin_id in seen:
                        continue
                    seen.add(meta.douyin_id)
                    reason = self._reject(meta, flt)
                    if reason == "old":
                        old += 1
                    elif reason == "likes":
                        few += 1
                    elif reason == "length":
                        length += 1
                    elif known.get(meta.douyin_id) == "done":
                        done += 1
                    else:
                        kept += 1
                        # The name is chosen once: a name the person edited survives later runs.
                        conn.execute("""
                            INSERT INTO music_videos(douyin_id, meta, keyword, name, found_at)
                            VALUES (?,?,?,?,?)
                            ON CONFLICT(douyin_id) DO UPDATE SET meta=excluded.meta""",
                            (meta.douyin_id, meta.model_dump_json(), keyword, music_name(meta, keyword), self.now()))
        return (f"Có {kept} video. Loại: {old} quá cũ, {few} ít like, {length} không hợp độ dài, "
                f"{done} đã tải.")

    # Download ---------------------------------------------------------------------------------------
    def _set(self, douyin_id: str, **values) -> None:
        cols = ", ".join(f"{k}=?" for k in values)
        with self.db._connect() as conn:
            conn.execute(f"UPDATE music_videos SET {cols} WHERE douyin_id=?", (*values.values(), douyin_id))

    def download(self, ids: list[str], names: dict[str, str]) -> None:
        """One video at a time; a failure is noted on its card and the rest carry on."""
        for douyin_id, name in names.items():
            if name.strip():
                self.rename(douyin_id, name)
        for douyin_id in ids:
            self._set(douyin_id, status="queued", error="")
        with self._download_lock:
            rows = {r["douyin_id"]: r for r in self._rows()}
            for douyin_id in ids:
                if douyin_id in rows:
                    self._download_one(rows[douyin_id])

    def _download_one(self, row) -> None:
        douyin_id = row["douyin_id"]
        meta = DouyinVideoMeta.model_validate_json(row["meta"])
        work = self.paths.work_dir / "music" / douyin_id
        try:
            work.mkdir(parents=True, exist_ok=True)
            self._set(douyin_id, status="downloading")
            raw = work / f"{douyin_id}.mp4"
            def progress(done: int, total: int, speed: float) -> None:
                self._progress[douyin_id] = (done, total, speed)

            try:
                self.provider().download_video(meta, raw, on_progress=progress)
            except DouyinFetchError:
                # Douyin refused both the found link and a fresh one: fetch it the way Series does,
                # through the signed-in browser, which also picks the sharpest clean stream.
                try:
                    self.studio.source(False).download(douyin_id, raw, on_progress=progress)
                except Exception as exc:
                    raise DouyinFetchError(
                        f"Douyin từ chối link tải video. Tải qua trình duyệt cũng lỗi: {exc}") from exc
            self._progress.pop(douyin_id, None)
            width, height = _probe_video_dimensions(raw)
            if not width > height:
                self._set(douyin_id, status="converting")
                with self.queue.turn(f"music-{douyin_id}"):
                    raw = pad_to_landscape(raw, work / "16x9.mp4")
                width, height = _probe_video_dimensions(raw)
            folder = self.folder()
            folder.mkdir(parents=True, exist_ok=True)
            with self.db._connect() as conn:
                name = conn.execute("SELECT name FROM music_videos WHERE douyin_id=?", (douyin_id,)).fetchone()[0]
            dest = unique_path(folder, safe_filename(name or music_name(meta, row["keyword"])))
            # Copy under a temporary name first: work_dir and the export folder may be on different
            # drives, and a copy cut short must never sit in the folder under the song's name.
            part = dest.with_name(dest.name + ".part")
            try:
                shutil.copyfile(raw, part)
                os.replace(part, dest)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            self._set(douyin_id, status="done", path=str(dest), width=width, height=height, error="")
        except Exception as exc:
            logging.getLogger(__name__).warning("Music download failed for %s", douyin_id, exc_info=True)
            self._set(douyin_id, status="error", error=str(exc) or type(exc).__name__)
        finally:
            self._progress.pop(douyin_id, None)
            shutil.rmtree(work, ignore_errors=True)
