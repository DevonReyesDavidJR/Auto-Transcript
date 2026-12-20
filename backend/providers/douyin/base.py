from abc import ABC, abstractmethod
from pathlib import Path
from typing import Iterator

from pydantic import BaseModel

from backend.models import DouyinVideoMeta


class DouyinAuthError(Exception):
    """Raised when Douyin authentication fails (expired cookie, captcha, or invalid API key)."""


class DouyinVerificationRequired(DouyinAuthError):
    """Douyin displayed its verification page during a channel scan."""


class DouyinNoResults(DouyinVerificationRequired):
    """A search came back empty: often a verification wall, sometimes just a quiet keyword."""


class DouyinFetchError(Exception):
    """Raised when fetching or downloading Douyin video data fails."""


class ChannelFeedPage(BaseModel):
    videos: list[DouyinVideoMeta]
    next_cursor: str | None = None
    has_more: bool = False
    notice: str | None = None


class DouyinProvider(ABC):
    @abstractmethod
    def fetch_channel_videos(
        self,
        profile_url: str,
        min_likes: int,
        max_duration_sec: int = 0,
        limit: int = 30,
        cursor: str | None = None,
    ) -> ChannelFeedPage:
        """Fetch a page of filtered videos from a Douyin user profile."""

    @abstractmethod
    def fetch_single_video(self, video_url: str) -> DouyinVideoMeta:
        """Fetch metadata for a single Douyin video URL."""

    @abstractmethod
    def download_video(self, meta: DouyinVideoMeta, dest_path: Path) -> Path:
        """Download watermark-free video to dest_path and return the saved path."""

    def _video_urls(self, meta: DouyinVideoMeta) -> Iterator[str]:
        """The saved link and its other hosts, then a fresh set. Douyin links expire within hours."""
        tried: set[str] = set()
        for url in [meta.video_url, *meta.video_mirrors]:
            if url and url not in tried:
                tried.add(url)
                yield url
        if meta.douyin_id:
            try:
                fresh = self.fetch_single_video(f"https://www.douyin.com/video/{meta.douyin_id}")
            except (DouyinAuthError, DouyinFetchError):
                return
            for url in [fresh.video_url, *fresh.video_mirrors]:
                if url and url not in tried:
                    tried.add(url)
                    yield url

    @abstractmethod
    def test_connection(self) -> bool:
        """Verify that credentials/connection work."""
