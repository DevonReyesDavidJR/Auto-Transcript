from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from backend.models import DouyinVideoMeta
from backend.providers.douyin.base import (
    ChannelFeedPage,
    DouyinAuthError,
    DouyinFetchError,
    DouyinProvider,
)
from backend.providers.douyin.cookie_provider import (
    DOUYIN_USER_AGENT,
    download_direct_stream,
    download_with_yt_dlp,
    extract_aweme_id,
    extract_sec_uid,
    parse_aweme_feed,
    parse_aweme_item,
    resolve_short_url,
)


class ApiDouyinProvider(DouyinProvider):
    """Pluggable adapter for third-party Douyin REST APIs (e.g., TikHub / RapidAPI)."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.api_key = api_key.strip()
        self.timeout = timeout
        self._client = client

    def _require_config(self) -> None:
        if not self.base_url or not self.api_key:
            raise DouyinAuthError(
                "Third-party Douyin API requires both Base URL and API Key in Settings."
            )

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": DOUYIN_USER_AGENT,
            "Accept": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "X-API-Key": self.api_key,
        }

    @contextmanager
    def _get_client(self) -> Iterator[httpx.Client]:
        if self._client is not None:
            yield self._client
            return
        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            yield client

    def _request_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        self._require_config()
        url = f"{self.base_url}{path}"
        with self._get_client() as client:
            try:
                resp = client.get(url, params=params, headers=self._headers())
            except httpx.HTTPError as exc:
                raise DouyinFetchError(f"Network error contacting Douyin API: {exc}") from exc

        if resp.status_code in (401, 403):
            raise DouyinAuthError(
                f"Douyin API rejected credentials (HTTP {resp.status_code}). "
                "Check your API key in Settings."
            )
        if resp.status_code >= 400:
            raise DouyinFetchError(f"Douyin API request failed with HTTP {resp.status_code}.")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise DouyinFetchError("Douyin API returned invalid JSON.") from exc

        if not isinstance(payload, dict):
            raise DouyinFetchError("Douyin API returned an unexpected payload.")

        code = payload.get("code")
        if code is not None and code not in (0, 200):
            msg = payload.get("message") or payload.get("msg") or "API error"
            if code in (401, 403):
                raise DouyinAuthError(
                    f"Douyin API rejected credentials (code={code}: {msg}). "
                    "Check your API key in Settings."
                )
            raise DouyinFetchError(f"Douyin API returned error (code={code}: {msg}).")

        # Unwrap common {"code": 200, "data": {...}} envelope used by TikHub/proxy APIs.
        if "data" in payload:
            inner = payload["data"]
            if not isinstance(inner, dict):
                raise DouyinFetchError("Douyin API returned empty or invalid data.")
            return inner
        return payload

    def fetch_channel_videos(
        self,
        profile_url: str,
        min_likes: int,
        max_duration_sec: int = 0,
        limit: int = 30,
        cursor: str | None = None,
    ) -> ChannelFeedPage:
        sec_uid = extract_sec_uid(profile_url)
        payload = self._request_json(
            "/api/v1/douyin/web/fetch_user_post_videos",
            params={
                "sec_user_id": sec_uid,
                "count": limit,
                "max_cursor": cursor or "0",
            },
        )
        return parse_aweme_feed(
            payload,
            min_likes=min_likes,
            max_duration_sec=max_duration_sec,
        )

    def fetch_single_video(self, video_url: str) -> DouyinVideoMeta:
        with self._get_client() as client:
            resolved_url = resolve_short_url(
                client,
                video_url,
                {"User-Agent": DOUYIN_USER_AGENT, "Referer": "https://www.douyin.com/"},
            )
        aweme_id = extract_aweme_id(resolved_url)
        payload = self._request_json(
            "/api/v1/douyin/web/fetch_one_video",
            params={"aweme_id": aweme_id},
        )
        detail = payload.get("aweme_detail") if isinstance(payload.get("aweme_detail"), dict) else payload
        meta = parse_aweme_item(detail)
        if meta is None:
            raise DouyinFetchError(
                f"Douyin item {aweme_id} is a photo slideshow or has no playable video."
            )
        return meta

    def download_video(
        self,
        meta: DouyinVideoMeta,
        dest_path: Path,
        on_progress: Callable[[int, int, float], None] | None = None,
    ) -> Path:
        for url in self._video_urls(meta):
            with self._get_client() as client:
                if download_direct_stream(
                    client,
                    url,
                    {"User-Agent": DOUYIN_USER_AGENT, "Referer": "https://www.douyin.com/"},
                    dest_path,
                    on_progress=on_progress,
                ):
                    return dest_path

        fallback_url = (
            f"https://www.douyin.com/video/{meta.douyin_id}"
            if meta.douyin_id
            else meta.video_url
        )
        if not fallback_url:
            raise DouyinFetchError("Cannot download video: missing both video_url and douyin_id.")
        return download_with_yt_dlp(fallback_url, dest_path)

    def test_connection(self) -> bool:
        if not self.base_url or not self.api_key:
            return False
        with self._get_client() as client:
            try:
                resp = client.get(f"{self.base_url}/health", headers=self._headers())
                return resp.status_code < 400
            except httpx.HTTPError:
                return False
