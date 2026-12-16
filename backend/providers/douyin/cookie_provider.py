from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
from typing import Any, Iterator
from urllib.parse import parse_qs, urlparse

import httpx

from backend.models import DouyinVideoMeta
from backend.providers.douyin.base import (
    ChannelFeedPage,
    DouyinAuthError,
    DouyinFetchError,
    DouyinProvider,
)

DOUYIN_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.0 Mobile/15E148 Safari/604.1"
)
_USER_POST_URL = "https://www.douyin.com/aweme/v1/web/aweme/post/"
_VIDEO_DETAIL_URL = "https://www.douyin.com/aweme/v1/web/aweme/detail/"
_SELF_PROFILE_URL = "https://www.douyin.com/aweme/v1/web/user/profile/self/"
_SELF_WEB_URL = "https://www.douyin.com/user/self"
_IESDOUYIN_SHARE_VIDEO_URL = "https://www.iesdouyin.com/share/video/{aweme_id}/"
_ROUTER_DATA_RE = re.compile(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>", re.S)

_SEC_UID_RE = re.compile(r"/user/([^/?#]+)")
_AWEME_ID_RE = re.compile(r"/(?:video|note)/(\d+)")


def extract_sec_uid(profile_url: str) -> str:
    raw = profile_url.strip()
    if not raw:
        raise DouyinFetchError("Douyin profile URL is empty.")
    match = _SEC_UID_RE.search(raw)
    if match:
        return match.group(1)
    if raw.startswith("MS4wLjAB"):
        return raw.split("?", 1)[0].strip("/")
    raise DouyinFetchError(
        f"Could not extract sec_uid from Douyin profile URL: {profile_url}"
    )


def extract_aweme_id(video_url: str) -> str:
    raw = video_url.strip()
    if not raw:
        raise DouyinFetchError("Douyin video URL is empty.")
    if raw.isdigit():
        return raw
    match = _AWEME_ID_RE.search(raw)
    if match:
        return match.group(1)
    parsed = urlparse(raw)
    modal_id = parse_qs(parsed.query).get("modal_id", [None])[0]
    if modal_id and modal_id.isdigit():
        return modal_id
    raise DouyinFetchError(f"Could not extract aweme_id from URL: {video_url}")


def parse_iesdouyin_router_data(html: str) -> dict[str, Any] | None:
    match = _ROUTER_DATA_RE.search(html)
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    loader = data.get("loaderData")
    if not isinstance(loader, dict):
        return None
    for value in loader.values():
        if isinstance(value, dict) and isinstance(value.get("videoInfoRes"), dict):
            items = value["videoInfoRes"].get("item_list")
            if isinstance(items, list) and items and isinstance(items[0], dict):
                return items[0]
    return None


def _find_playwright_chromium() -> str | None:
    patterns = (
        "Library/Caches/ms-playwright/chromium-*/chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        "Library/Caches/ms-playwright/chromium-*/chrome-*/chrome",
    )
    home = Path.home()
    for pattern in patterns:
        matches = sorted(home.glob(pattern), reverse=True)
        for match in matches:
            if match.is_file():
                return str(match)
    return None


def normalize_cookie_input(raw: str) -> str:
    """Accept either a 'k=v; k2=v2' header string or Netscape cookies.txt content."""
    text = raw.strip()
    if not text:
        return ""
    if "\n" not in text and "\t" not in text:
        return text

    pairs: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" in line:
            cols = line.split("\t")
            if len(cols) >= 7:
                name = cols[5].strip()
                value = cols[6].strip()
                if name:
                    pairs.append(f"{name}={value}")
        elif "=" in stripped:
            for part in stripped.split(";"):
                part = part.strip()
                if "=" in part:
                    k, v = part.split("=", 1)
                    if k.strip():
                        pairs.append(f"{k.strip()}={v.strip()}")
    return "; ".join(pairs)


def _parse_cookie_header(cookie_str: str) -> list[dict[str, str]]:
    normalized = normalize_cookie_input(cookie_str)
    cookies: list[dict[str, str]] = []
    for part in normalized.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            cookies.append(
                {"name": name, "value": value.strip(), "domain": ".douyin.com", "path": "/"}
            )
    return cookies


def fetch_channel_payload_via_playwright(
    profile_url: str,
    cookie: str,
    limit: int = 30,
    cursor: str | None = None,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    captured: list[dict[str, Any]] = []
    exe = _find_playwright_chromium()
    launch_kwargs: dict[str, Any] = {"headless": True}
    if exe:
        launch_kwargs["executable_path"] = exe

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        try:
            ctx = browser.new_context(user_agent=DOUYIN_USER_AGENT)
            cookies = _parse_cookie_header(cookie)
            if cookies:
                ctx.add_cookies(cookies)
            page = ctx.new_page()

            def on_response(resp) -> None:
                if "/aweme/v1/web/aweme/post/" not in resp.url or resp.status != 200:
                    return
                try:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("aweme_list"), list):
                        captured.append(data)
                except Exception:
                    pass

            page.on("response", on_response)
            page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)

            for _ in range(30):
                if captured:
                    break
                page.wait_for_timeout(400)

            # Scroll to load additional pages if requested (load_more cursor or < limit items)
            target_count = max(limit, 30) * (2 if cursor else 1)
            scroll_attempts = 0
            while captured and scroll_attempts < 4:
                total_seen = sum(len(c.get("aweme_list") or []) for c in captured)
                last_has_more = bool(captured[-1].get("has_more"))
                if not last_has_more or (not cursor and total_seen >= limit):
                    break
                if cursor and total_seen >= target_count:
                    break
                prev_pages = len(captured)
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                for _ in range(10):
                    if len(captured) > prev_pages:
                        break
                    page.wait_for_timeout(400)
                scroll_attempts += 1
        finally:
            browser.close()

    if not captured:
        raise DouyinAuthError(
            "Douyin did not return a channel feed (cookie may have expired or hit a captcha). "
            "Please refresh your Douyin cookie in Settings."
        )

    merged_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for page_data in captured:
        for item in page_data.get("aweme_list") or []:
            if not isinstance(item, dict):
                continue
            aid = str(item.get("aweme_id") or "")
            if aid and aid in seen_ids:
                continue
            if aid:
                seen_ids.add(aid)
            merged_items.append(item)

    last_page = captured[-1]
    return {
        "status_code": 0,
        "aweme_list": merged_items[: max(limit, len(merged_items)) if cursor else limit],
        "has_more": last_page.get("has_more", 0),
        "max_cursor": last_page.get("max_cursor"),
    }


def strip_watermark_url(url: str) -> str:
    cleaned = url.replace("playwm", "play")
    # Upgrade iesdouyin/snssdk mobile share ratio caps (540p/720p) to highest available (1080p+)
    cleaned = re.sub(r"([?&])ratio=(?:480p|540p|720p)\b", r"\1ratio=1080p", cleaned)
    return cleaned


def _select_highest_quality_url(video: dict[str, Any]) -> str:
    """Pick the highest-resolution, highest-bitrate stream from Douyin's video metadata."""
    bit_rates = video.get("bit_rate")
    if isinstance(bit_rates, list) and bit_rates:
        best_url = ""
        best_score: tuple[int, int, int] = (-1, -1, -1)
        for entry in bit_rates:
            if not isinstance(entry, dict):
                continue
            pa = entry.get("play_addr")
            if not isinstance(pa, dict):
                continue
            urls = pa.get("url_list")
            if not isinstance(urls, list) or not urls:
                continue
            url = str(urls[0]).strip()
            if not url:
                continue
            w = int(pa.get("width") or 0)
            h = int(pa.get("height") or 0)
            br = int(entry.get("bit_rate") or 0)
            size = int(pa.get("data_size") or 0)
            score = (w * h, br, size)
            if score > best_score:
                best_score = score
                best_url = url
        if best_url:
            return strip_watermark_url(best_url)

    for key in ("play_addr", "play_addr_h264", "play_addr_265"):
        pa = video.get(key)
        if isinstance(pa, dict):
            url_list = pa.get("url_list")
            if isinstance(url_list, list) and url_list:
                raw_url = str(url_list[0]).strip()
                if raw_url:
                    return strip_watermark_url(raw_url)
    return ""


def resolve_short_url(client: httpx.Client, url: str, headers: dict[str, str]) -> str:
    resolved = url.strip()
    if "v.douyin.com" not in resolved:
        return resolved
    try:
        resp = client.get(resolved, headers=headers, follow_redirects=True)
        return str(resp.url)
    except httpx.HTTPError as exc:
        raise DouyinFetchError(f"Failed to resolve short Douyin link: {exc}") from exc


def parse_aweme_item(item: dict[str, Any]) -> DouyinVideoMeta | None:
    if not isinstance(item, dict):
        return None
    # Skip Douyin photo slideshows (aweme_type == 68 or image gallery posts).
    if item.get("aweme_type") == 68 or item.get("images"):
        return None

    douyin_id = str(item.get("aweme_id") or "").strip()
    if not douyin_id:
        return None

    video = item.get("video")
    if not isinstance(video, dict):
        return None

    duration_ms = video.get("duration") or item.get("duration") or 0
    try:
        duration_sec = float(duration_ms) / 1000.0
    except (TypeError, ValueError):
        return None
    if duration_sec <= 0:
        return None

    stats = item.get("statistics") or {}
    like_count = int(stats.get("digg_count") or 0) if isinstance(stats, dict) else 0

    video_url = _select_highest_quality_url(video)

    cover = video.get("cover") or video.get("origin_cover") or {}
    cover_list = cover.get("url_list") if isinstance(cover, dict) else None
    cover_url = str(cover_list[0]) if isinstance(cover_list, list) and cover_list else ""

    title = str(item.get("desc") or "").strip()

    return DouyinVideoMeta(
        douyin_id=douyin_id,
        title=title,
        like_count=like_count,
        duration_sec=duration_sec,
        cover_url=cover_url,
        video_url=video_url,
    )


def parse_aweme_feed(
    payload: Any,
    min_likes: int,
    max_duration_sec: int = 0,
) -> ChannelFeedPage:
    if not isinstance(payload, dict):
        raise DouyinAuthError(
            "Douyin returned a non-JSON or captcha response. "
            "Please refresh your Douyin cookie in Settings."
        )

    status_code = payload.get("status_code")
    if status_code not in (0, None):
        status_msg = payload.get("status_msg") or "authentication required"
        raise DouyinAuthError(
            f"Douyin rejected the request (status_code={status_code}: {status_msg}). "
            "Please refresh your Douyin cookie in Settings."
        )

    aweme_list = payload.get("aweme_list")
    if not isinstance(aweme_list, list):
        raise DouyinAuthError(
            "Douyin returned an empty or blocked feed (aweme_list missing). "
            "Your cookie may have expired or hit a captcha — please update it in Settings."
        )

    videos: list[DouyinVideoMeta] = []
    for item in aweme_list:
        meta = parse_aweme_item(item)
        if meta is None:
            continue
        if meta.like_count < min_likes:
            continue
        if max_duration_sec > 0 and meta.duration_sec > max_duration_sec:
            continue
        videos.append(meta)

    has_more = bool(payload.get("has_more"))
    raw_cursor = payload.get("max_cursor")
    next_cursor = str(raw_cursor) if raw_cursor not in (None, "", 0, "0") else None

    return ChannelFeedPage(
        videos=videos,
        next_cursor=next_cursor,
        has_more=has_more,
    )


def download_direct_stream(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    dest_path: Path,
) -> bool:
    if not url:
        return False
    try:
        with client.stream("GET", url, headers=headers, follow_redirects=True) as resp:
            if resp.status_code >= 400:
                return False
            content_type = resp.headers.get("content-type", "").lower()
            if "text/html" in content_type or "application/json" in content_type:
                return False
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            total = 0
            with dest_path.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
                        total += len(chunk)
            if total == 0:
                dest_path.unlink(missing_ok=True)
                return False
            return True
    except httpx.HTTPError:
        dest_path.unlink(missing_ok=True)
        return False


def download_with_yt_dlp(url: str, dest_path: Path, cookie: str = "") -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--merge-output-format",
        "mp4",
        "-o",
        str(dest_path),
    ]
    if cookie:
        cmd.extend(["--add-header", f"Cookie:{cookie}"])
    cmd.append(url)
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        stderr = getattr(exc, "stderr", "") or str(exc)
        raise DouyinFetchError(f"yt-dlp fallback failed for {url}: {stderr.strip()}") from exc

    if not dest_path.exists() or dest_path.stat().st_size == 0:
        raise DouyinFetchError(f"yt-dlp finished but output file is missing: {dest_path}")
    return dest_path


class CookieDouyinProvider(DouyinProvider):
    def __init__(
        self,
        cookie: str = "",
        timeout: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.cookie = normalize_cookie_input(cookie)
        self.timeout = timeout
        self._client = client

    def _headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": DOUYIN_USER_AGENT,
            "Referer": "https://www.douyin.com/",
            "Accept": "application/json, text/plain, */*",
        }
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    @contextmanager
    def _get_client(self) -> Iterator[httpx.Client]:
        if self._client is not None:
            yield self._client
            return
        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            yield client

    def _request_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        with self._get_client() as client:
            try:
                resp = client.get(url, params=params, headers=self._headers())
            except httpx.HTTPError as exc:
                raise DouyinFetchError(f"Network error contacting Douyin: {exc}") from exc

        if resp.status_code in (401, 403):
            raise DouyinAuthError(
                f"Douyin returned HTTP {resp.status_code}. "
                "Please refresh your Douyin cookie in Settings."
            )
        if resp.status_code >= 400:
            raise DouyinFetchError(f"Douyin request failed with HTTP {resp.status_code}.")

        text = resp.text.strip()
        if not text or text.startswith("<"):
            raise DouyinAuthError(
                "Douyin returned HTML or an empty body (likely captcha or expired cookie). "
                "Please refresh your Douyin cookie in Settings."
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise DouyinAuthError(
                "Douyin returned invalid JSON (likely captcha or expired cookie). "
                "Please refresh your Douyin cookie in Settings."
            ) from exc

        if not isinstance(data, dict):
            raise DouyinAuthError(
                "Douyin returned an unexpected payload. Please refresh your Douyin cookie in Settings."
            )
        return data

    def fetch_channel_videos(
        self,
        profile_url: str,
        min_likes: int,
        max_duration_sec: int = 0,
        limit: int = 30,
        cursor: str | None = None,
    ) -> ChannelFeedPage:
        sec_uid = extract_sec_uid(profile_url)
        if self._client is None and self.cookie:
            canonical_url = f"https://www.douyin.com/user/{sec_uid}"
            payload = fetch_channel_payload_via_playwright(
                canonical_url,
                cookie=self.cookie,
                limit=limit,
                cursor=cursor,
            )
            return parse_aweme_feed(
                payload,
                min_likes=min_likes,
                max_duration_sec=max_duration_sec,
            )

        params = {
            "sec_user_id": sec_uid,
            "count": limit,
            "max_cursor": cursor or "0",
            "device_platform": "webapp",
            "aid": "6383",
        }
        payload = self._request_json(_USER_POST_URL, params=params)
        return parse_aweme_feed(
            payload,
            min_likes=min_likes,
            max_duration_sec=max_duration_sec,
        )

    def _fetch_single_via_share_page(self, aweme_id: str) -> DouyinVideoMeta | None:
        url = _IESDOUYIN_SHARE_VIDEO_URL.format(aweme_id=aweme_id)
        with self._get_client() as client:
            try:
                resp = client.get(url, headers={"User-Agent": MOBILE_USER_AGENT}, follow_redirects=True)
            except httpx.HTTPError:
                return None
        if resp.status_code != 200:
            return None
        detail = parse_iesdouyin_router_data(resp.text)
        if detail is None:
            return None
        return parse_aweme_item(detail)

    def fetch_single_video(self, video_url: str) -> DouyinVideoMeta:
        with self._get_client() as client:
            resolved_url = resolve_short_url(client, video_url, self._headers())

        aweme_id = extract_aweme_id(resolved_url)
        share_meta = self._fetch_single_via_share_page(aweme_id)
        if share_meta is not None:
            return share_meta

        payload = self._request_json(
            _VIDEO_DETAIL_URL,
            params={"aweme_id": aweme_id, "device_platform": "webapp", "aid": "6383"},
        )
        if payload.get("status_code") not in (0, None):
            raise DouyinAuthError(
                f"Douyin rejected video detail request (status_code={payload.get('status_code')}). "
                "Please refresh your Douyin cookie in Settings."
            )
        detail = payload.get("aweme_detail")
        if not isinstance(detail, dict):
            raise DouyinFetchError(f"Douyin video {aweme_id} was not found or is unavailable.")
        meta = parse_aweme_item(detail)
        if meta is None:
            raise DouyinFetchError(
                f"Douyin item {aweme_id} is a photo slideshow or has no playable video."
            )
        return meta

    def download_video(self, meta: DouyinVideoMeta, dest_path: Path) -> Path:
        if meta.video_url:
            with self._get_client() as client:
                if download_direct_stream(client, meta.video_url, {"User-Agent": MOBILE_USER_AGENT}, dest_path):
                    return dest_path
                if download_direct_stream(client, meta.video_url, self._headers(), dest_path):
                    return dest_path

        fallback_url = (
            f"https://www.douyin.com/video/{meta.douyin_id}"
            if meta.douyin_id
            else meta.video_url
        )
        if not fallback_url:
            raise DouyinFetchError("Cannot download video: missing both video_url and douyin_id.")
        return download_with_yt_dlp(fallback_url, dest_path, cookie=self.cookie)

    def test_connection(self) -> bool:
        if not self.cookie:
            return False
        with self._get_client() as client:
            try:
                resp = client.get(_SELF_WEB_URL, headers=self._headers(), follow_redirects=True)
                if resp.status_code == 200 and (
                    "isLogin%22%3Atrue" in resp.text
                    or '"isLogin":true' in resp.text
                    or "secUid" in resp.text
                ):
                    return True
            except httpx.HTTPError:
                pass
        try:
            payload = self._request_json(
                _SELF_PROFILE_URL,
                params={"device_platform": "webapp", "aid": "6383"},
            )
            return payload.get("status_code") == 0
        except (DouyinAuthError, DouyinFetchError):
            return False
