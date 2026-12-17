"""Find Shorts candidates by topic, from saved channels and Douyin search."""
import re
from threading import Lock
import time
from typing import Literal

from pydantic import BaseModel, Field

from backend.models import Video
from backend.providers.douyin import DouyinAuthError, DouyinFetchError, get_douyin_provider
from backend.providers.douyin.base import DouyinVerificationRequired

_MAX_KEYWORDS = 5


class FindFilter(BaseModel):
    topic: str = ""  # as typed, any language
    keywords: str = ""  # Chinese, comma separated
    channels: bool = True
    douyin: bool = True
    orientation: Literal["prefer_portrait", "portrait", "any"] = "prefer_portrait"
    min_likes: int = Field(default=50000, ge=0)
    max_duration_sec: int = Field(default=180, ge=0)  # 0 = no limit. Shorts allow 3 minutes.
    interval_hours: int = Field(default=0, ge=0)

    def terms(self) -> list[str]:
        words = (w.strip() for w in re.split(r"[,，、;；\n]+", self.keywords))
        return list(dict.fromkeys(w for w in words if w))[:_MAX_KEYWORDS]


class FindStatus(BaseModel):
    filter: FindFilter
    scanning: bool = False
    message: str = ""
    needs_verification: bool = False
    last_run: float = 0
    videos: list[Video] = Field(default_factory=list)


def select(videos: list[Video], topics: dict[int, set[str]], flt: FindFilter) -> list[Video]:
    terms = flt.terms()

    def portrait(v: Video) -> bool:
        return 0 < v.width <= v.height  # YouTube takes square video as a Short too

    chosen = [
        v for v in videos
        if v.like_count >= flt.min_likes
        and (not flt.max_duration_sec or v.duration_sec <= flt.max_duration_sec)
        and (flt.orientation != "portrait" or portrait(v))
        and (not terms or any(t.lower() in v.title.lower() or t in topics.get(v.id, ()) for t in terms))
    ]
    return sorted(chosen, key=lambda v: (flt.orientation == "prefer_portrait" and not portrait(v), -v.like_count))


class Finder:
    def __init__(self, studio):
        self.studio = studio
        self.db = studio.db
        self.store = studio.store
        self._lock = Lock()

    def filter(self) -> FindFilter:
        raw = self.store.state().get("find_filter")
        return FindFilter.model_validate_json(raw) if raw else FindFilter()

    def save(self, flt: FindFilter) -> None:
        self.store.set(find_filter=flt.model_dump_json())

    def status(self) -> FindStatus:
        state = self.store.state()
        flt = self.filter()
        return FindStatus(
            filter=flt, scanning=self._lock.locked(), message=state.get("find_message", ""),
            needs_verification=state.get("find_verify") == "1",
            last_run=float(state.get("find_last", 0)),
            videos=select(self.db.list_videos(), self.db.video_topics(), flt),
        )

    def due(self) -> bool:
        hours = self.filter().interval_hours
        return hours > 0 and time.time() - float(self.store.state().get("find_last", 0)) >= hours * 3600

    def run(self, interactive: bool = False) -> None:
        """interactive opens a visible browser for the search, so a person can pass the CAPTCHA."""
        if not self._lock.acquire(blocking=False):
            return
        try:
            flt = self.filter()
            before = {v.id for v in self.db.list_videos()}
            # Saved first, so a failing source waits for the next interval instead of retrying every minute.
            self.store.set(find_last=str(time.time()), find_message="Đang quét…", find_verify="0")
            problems: list[str] = []
            verify = False
            try:
                found: set[int] = set()
                if flt.channels and not interactive:
                    self._channels(flt, found, problems)
                if flt.douyin:
                    verify = self._search(flt, found, problems, interactive)
                shown = {v.id for v in select(self.db.list_videos(), self.db.video_topics(), flt)}
                problems.insert(0, f"Có {len((found & shown) - before)} video mới phù hợp.")
            except Exception as exc:
                problems.append(str(exc))
                raise
            finally:
                self.store.set(find_message=" ".join(problems), find_verify="1" if verify else "0")
        finally:
            self._lock.release()

    def _channels(self, flt: FindFilter, found: set[int], problems: list[str]) -> None:
        provider = get_douyin_provider(self.db.get_settings())
        terms = [t.lower() for t in flt.terms()]
        for channel in self.db.list_channels():
            try:
                page = provider.fetch_channel_videos(channel.profile_url, flt.min_likes, flt.max_duration_sec)
            except DouyinAuthError as exc:
                problems.append(f"Dừng quét kênh ở “{channel.name}”: {str(exc) or 'Douyin yêu cầu xác minh.'}")
                return  # every other channel would hit the same wall
            except DouyinFetchError as exc:
                problems.append(f"Kênh “{channel.name}”: {exc}")
                continue
            for meta in page.videos:
                if not terms or any(t in meta.title.lower() for t in terms):
                    found.add(self.db.upsert_video(meta, channel_id=channel.id))

    def _search(self, flt: FindFilter, found: set[int], problems: list[str], interactive: bool) -> bool:
        """Returns True when Douyin wants a person to verify."""
        source = self.studio.source(interactive)
        for term in flt.terms():
            try:
                videos = source.search(term)
            except DouyinVerificationRequired as exc:
                problems.append(str(exc))
                return True
            except DouyinFetchError as exc:
                problems.append(str(exc))
                continue
            for meta in videos:
                if meta.like_count >= flt.min_likes and (
                    not flt.max_duration_sec or meta.duration_sec <= flt.max_duration_sec
                ):
                    video_id = self.db.upsert_video(meta)
                    self.db.tag_video(video_id, term)
                    found.add(video_id)
        return False
