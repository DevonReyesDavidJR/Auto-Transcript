"""Phim lẻ: search Douyin for single AI short films and send the chosen ones to Kho video, in English."""
import logging
from threading import Lock
import time
from typing import Literal

from pydantic import BaseModel, Field

from backend.models import DouyinVideoMeta
from backend.music import first_link
from backend.providers.douyin import get_douyin_provider
from backend.providers.douyin.base import DouyinVerificationRequired

DEFAULT_KEYWORDS = ["AI短剧", "AI短片", "AI电影", "AI漫剧", "AI动画短片"]
TAKEN_THAI = "Đã có trong Kho video (tiếng Thái)."
_DAY = 86400


class FilmFilter(BaseModel):
    keywords: list[str] = Field(default_factory=lambda: list(DEFAULT_KEYWORDS))
    days: Literal[7, 30] = 30
    min_likes: int = Field(default=5000, ge=0)
    min_duration_sec: int = Field(default=60, ge=0)
    max_duration_sec: int = Field(default=1200, ge=0)  # 0 = no limit


class FilmItem(BaseModel):
    douyin_id: str
    title: str
    author: str
    cover_url: str
    likes: int
    duration_sec: float
    width: int
    height: int
    create_time: int
    landscape: bool
    added: bool


class FilmStatus(BaseModel):
    filter: FilmFilter
    scanning: bool
    message: str
    needs_verification: bool
    items: list[FilmItem]


class FilmService:
    def __init__(self, db, studio, now=time.time, provider=None):
        self.db, self.studio, self.now = db, studio, now
        self.provider = provider or (lambda: get_douyin_provider(self.db.get_settings()))
        self._run_lock = Lock()
        with self.db._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS film_videos (
                    douyin_id TEXT PRIMARY KEY, meta TEXT NOT NULL, keyword TEXT NOT NULL,
                    found_at REAL NOT NULL, added INTEGER NOT NULL DEFAULT 0
                )""")

    def filter(self) -> FilmFilter:
        raw = self.studio.store.state().get("film_filter")
        return FilmFilter.model_validate_json(raw) if raw else FilmFilter()

    def save(self, flt: FilmFilter) -> None:
        self.studio.store.set(film_filter=flt.model_dump_json())

    def _rows(self) -> list:
        with self.db._connect() as conn:
            return conn.execute("SELECT * FROM film_videos").fetchall()

    def _reject(self, meta: DouyinVideoMeta, flt: FilmFilter) -> str | None:
        """Why the filter turns this video away ("old", "likes", "length"), or None if it passes."""
        if meta.create_time and meta.create_time < self.now() - flt.days * _DAY:
            return "old"
        if meta.like_count < flt.min_likes:
            return "likes"
        if meta.duration_sec < flt.min_duration_sec or (
                flt.max_duration_sec and meta.duration_sec > flt.max_duration_sec):
            return "length"
        return None

    def status(self, show_added: bool = False) -> FilmStatus:
        flt = self.filter()
        items = []
        library = self.db.in_library()  # "added" means in Kho video now, whichever page put it there
        for row in self._rows():
            meta = DouyinVideoMeta.model_validate_json(row["meta"])
            added = meta.douyin_id in library
            if (added and not show_added) or (not added and self._reject(meta, flt)):
                continue
            items.append(FilmItem(
                douyin_id=meta.douyin_id, title=meta.title, author=meta.author, cover_url=meta.cover_url,
                likes=meta.like_count, duration_sec=meta.duration_sec, width=meta.width, height=meta.height,
                create_time=meta.create_time, landscape=meta.width > meta.height > 0, added=added))
        items.sort(key=lambda i: (not i.landscape, -i.likes))
        state = self.studio.store.state()
        return FilmStatus(filter=flt, scanning=self._run_lock.locked(), message=state.get("film_message", ""),
                          needs_verification=state.get("film_verify") == "1", items=items)

    def run(self, interactive: bool = False) -> None:
        if not self._run_lock.acquire(blocking=False):
            return
        try:
            flt = self.filter()
            self.studio.store.set(film_message="Đang tìm…", film_verify="0")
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
                logging.getLogger(__name__).exception("Film search failed")
                parts = [str(exc) or "Tìm thất bại."]
            self.studio.store.set(film_message=" ".join(parts), film_verify="1" if verify else "0")
        finally:
            self._run_lock.release()

    def _keep(self, found: dict[str, list[DouyinVideoMeta]], flt: FilmFilter) -> str:
        counts = {"old": 0, "likes": 0, "length": 0}
        added = kept = 0
        library = self.db.in_library()
        seen: set[str] = set()
        with self.db._connect() as conn:
            for keyword, metas in found.items():
                for meta in metas:
                    if meta.douyin_id in seen:
                        continue
                    seen.add(meta.douyin_id)
                    reason = self._reject(meta, flt)
                    if reason:
                        counts[reason] += 1
                    else:
                        if meta.douyin_id in library:
                            added += 1
                        else:
                            kept += 1
                        conn.execute("""
                            INSERT INTO film_videos(douyin_id, meta, keyword, found_at) VALUES (?,?,?,?)
                            ON CONFLICT(douyin_id) DO UPDATE SET meta=excluded.meta""",
                            (meta.douyin_id, meta.model_dump_json(), keyword, self.now()))
        return (f"Có {kept} phim. Loại: {counts['old']} quá cũ, {counts['likes']} ít like, "
                f"{counts['length']} không hợp độ dài, {added} đã đưa vào Kho video.")

    def add(self, ids: list[str]) -> dict:
        """Send films to Kho video as English. A video already there in Thai stays Thai and is refused."""
        rows = {r["douyin_id"]: r for r in self._rows()}
        added, refused = [], {}
        for douyin_id in ids:
            row = rows.get(douyin_id)
            if row is None:
                refused[douyin_id] = "Không thấy video."
                continue
            if self.db.video_lang(douyin_id) == "th":
                refused[douyin_id] = TAKEN_THAI
                continue
            self.db.restore_video(douyin_id)  # added on purpose: a film deleted earlier comes back
            self.db.upsert_video(DouyinVideoMeta.model_validate_json(row["meta"]), lang="en")
            with self.db._connect() as conn:
                conn.execute("UPDATE film_videos SET added=1 WHERE douyin_id=?", (douyin_id,))
            added.append(douyin_id)
        return {"added": added, "refused": refused}

    def add_link(self, text: str) -> dict:
        """One film from a pasted link, straight to Kho video in English (refused if it is there in Thai)."""
        link = first_link(text)  # a paste without a link is refused before Douyin is asked
        meta = self.provider().fetch_single_video(link)
        with self.db._connect() as conn:
            conn.execute("""
                INSERT INTO film_videos(douyin_id, meta, keyword, found_at) VALUES (?,?,?,?)
                ON CONFLICT(douyin_id) DO UPDATE SET meta=excluded.meta""",
                (meta.douyin_id, meta.model_dump_json(), "", self.now()))
        return self.add([meta.douyin_id])
