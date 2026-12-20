from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import os
import re
import shutil
import subprocess
from threading import Lock
from time import monotonic, sleep
from typing import Any, Callable, Iterator
from urllib.parse import parse_qs, quote, urlencode, urlparse

import httpx

from backend.models import DouyinVideoMeta
from backend.providers.douyin.base import (
    ChannelFeedPage,
    DouyinAuthError,
    DouyinFetchError,
    DouyinProvider,
    DouyinVerificationRequired,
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
_MIX_AWEME_URL = "https://www.douyin.com/aweme/v1/web/mix/aweme/"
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
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return None  # Playwright resolves its own browser from that folder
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
    interactive: bool = False,
) -> dict[str, Any]:
    from playwright.sync_api import Error as PlaywrightError, sync_playwright

    # A native page may exceed the scan limit. Keep its unconsumed offset
    # along with the request cursor so the next scan resumes on the right post.
    request_cursor, _, raw_offset = (cursor or "0").partition(":")
    offset = int(raw_offset) if raw_offset.isdecimal() else 0
    sec_uid = extract_sec_uid(profile_url)
    pages: dict[str, dict[str, Any]] = {}
    exe = _find_playwright_chromium()
    launch_kwargs: dict[str, Any] = {"headless": not interactive}
    if exe:
        launch_kwargs["executable_path"] = exe

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        ctx = None
        try:
            ctx = browser.new_context(user_agent=DOUYIN_USER_AGENT)
            ctx.add_cookies(_parse_cookie_header(cookie))
            page = ctx.new_page()

            def on_response(resp) -> None:
                if "/aweme/v1/web/aweme/post/" not in resp.url or resp.status != 200:
                    return
                params = parse_qs(urlparse(resp.url).query)
                if params.get("sec_user_id", [None])[0] != sec_uid:
                    return
                key = params.get("max_cursor", ["0"])[0]
                try:
                    data = resp.json()
                except Exception:
                    return
                if isinstance(data, dict):
                    pages[key] = data

            page.on("response", on_response)
            page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)
            original = urlparse(profile_url)
            cards = page.locator('[data-e2e="user-post-list"] a[href*="/video/"]')
            deadline = monotonic() + (180 if interactive else 45 if cursor else 12)
            cards_since = None
            verifying = False
            while request_cursor not in pages and monotonic() < deadline:
                # A human can finish Douyin's own challenge in this same window.
                verifying = "验证码" in page.title()
                if verifying:
                    if not interactive:
                        raise DouyinVerificationRequired()
                else:
                    current = urlparse(page.url)
                    on_channel = (current.hostname, current.path.rstrip("/")) == (
                        original.hostname, original.path.rstrip("/")
                    )
                    if on_channel and cards.count():
                        if cursor:
                            cards.last.evaluate("el => el.scrollIntoView({block: 'end'})")
                        else:
                            if cards_since is None:
                                cards_since = monotonic()
                            if monotonic() - cards_since >= 2:
                                break
                    else:
                        cards_since = None
                page.wait_for_timeout(400)
            if verifying and request_cursor not in pages:
                raise DouyinVerificationRequired()
            if request_cursor in pages:
                payload = pages[request_cursor]
                items = payload.get("aweme_list")
                if not isinstance(items, list):
                    return payload
                stop = offset + limit
                if stop < len(items):
                    return {
                        **payload,
                        "aweme_list": items[offset:stop],
                        "has_more": 1,
                        "max_cursor": f"{request_cursor}:{stop}",
                    }
                return {**payload, "aweme_list": items[offset:]}

            if cursor:
                raise DouyinFetchError(
                    "Douyin chưa tải được trang video cũ hơn. Hãy thử lại hoặc chọn Quét ngay."
                )

            # Douyin can show public post cards without returning a feed response.
            # Scope discovery to the creator's posts, excluding recommendations.
            current = urlparse(page.url)
            if (current.hostname, current.path.rstrip("/")) != (original.hostname, original.path.rstrip("/")):
                raise DouyinFetchError("Douyin chưa mở được trang bài đăng của kênh.")
            links = cards.evaluate_all("els => els.map(el => el.pathname)")
            ids = list(dict.fromkeys(extract_aweme_id(link) for link in links))
            if ids:
                return {"visible_video_ids": ids[:limit]}
        except PlaywrightError as exc:
            if not browser.is_connected() or (ctx is not None and not ctx.pages):
                raise DouyinFetchError("Đã đóng cửa sổ Douyin trước khi quét xong.") from exc
            raise DouyinFetchError("Chưa tải được trang kênh Douyin. Hãy thử quét lại.") from exc
        finally:
            browser.close()

    raise DouyinFetchError(
        "Douyin chưa trả danh sách bài đăng của kênh. Chọn “Quét trong trình duyệt” "
        "để xem trạng thái trang và mở mục bài đăng (作品)."
    )


def strip_watermark_url(url: str) -> str:
    cleaned = url.replace("playwm", "play")
    # Upgrade iesdouyin/snssdk mobile share ratio caps (540p/720p) to highest available (1080p+)
    cleaned = re.sub(r"([?&])ratio=(?:480p|540p|720p)\b", r"\1ratio=1080p", cleaned)
    return cleaned


# What Douyin's own web page sends with every /aweme/v1/web/ call, matching
# DOUYIN_USER_AGENT (Chrome 131 on a Mac). Values from Douyin_TikTok_Download_API.
_WEB_BASE_PARAMS: dict[str, str] = {
    "device_platform": "webapp", "aid": "6383", "channel": "channel_pc_web",
    "pc_client_type": "1", "version_code": "290100", "version_name": "29.1.0",
    "cookie_enabled": "true", "screen_width": "1440", "screen_height": "900",
    "browser_language": "zh-CN", "browser_platform": "MacIntel", "browser_name": "Chrome",
    "browser_version": "131.0.0.0", "browser_online": "true", "engine_name": "Blink",
    "engine_version": "131.0.0.0", "os_name": "Mac OS", "os_version": "10.15.7",
    "cpu_core_num": "8", "device_memory": "8", "platform": "PC", "downlink": "10",
    "effective_type": "4g", "round_trip_time": "50", "update_version_code": "170400",
}


def _cookie_value(cookie: str, name: str) -> str:
    for part in cookie.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value.strip()
    return ""


# A visitor's identity for the web API when no login cookie is set, the way
# Douyin_TikTok_Download_API v5 mints one: a ttwid from ByteDance's public
# registration call, with msToken and s_v_web_id made locally.
_GUEST_TTL_SEC = 6 * 3600
_GUEST_RETRY_SEC = 300
_guest_lock = Lock()
_guest: dict[str, Any] = {"cookie": "", "until": 0.0}


def guest_cookie(client: httpx.Client | None = None) -> str:
    """Cookies of a not-logged-in visitor, reused for a few hours.

    Without a ttwid (the registration call failed) the cookie still carries
    msToken and s_v_web_id; that failure is retried after a few minutes.
    """
    from backend.providers.douyin._dtk5.signing import TokenError, gen_false_ms_token, gen_s_v_web_id, gen_ttwid

    with _guest_lock:
        if _guest["cookie"] and monotonic() < _guest["until"]:
            return _guest["cookie"]
        parts = [f"msToken={gen_false_ms_token()}", f"s_v_web_id={gen_s_v_web_id()}"]
        ttl = _GUEST_RETRY_SEC
        try:
            if client is None:
                with httpx.Client(timeout=15) as own:
                    ttwid = gen_ttwid(own)
            else:
                ttwid = gen_ttwid(client)
            parts.insert(0, f"ttwid={ttwid}")
            ttl = _GUEST_TTL_SEC
        except TokenError:
            pass
        _guest.update(cookie="; ".join(parts), until=monotonic() + ttl)
        return _guest["cookie"]


def forget_guest_cookie() -> None:
    """Drop the visitor identity, so the next call mints a fresh one."""
    with _guest_lock:
        _guest.update(cookie="", until=0.0)


def _signed_web_url(url: str, params: dict[str, str], cookie: str) -> str:
    """``url`` with the page's usual parameters and an ``a_bogus`` signature, the way douyin.com sends it."""
    from urllib.parse import quote, urlencode

    from backend.providers.douyin._dtk5.signing import ABogus, browser_info_from_screen

    query_params = {**_WEB_BASE_PARAMS, **params}
    fingerprint = _cookie_value(cookie, "s_v_web_id")
    if fingerprint:
        query_params.update(verifyFp=fingerprint, fp=fingerprint)
    token = _cookie_value(cookie, "msToken")
    if token:
        query_params["msToken"] = token
    query = urlencode(query_params)  # the signature covers these exact bytes
    info = browser_info_from_screen(1440, 900, "MacIntel")
    bogus = ABogus(DOUYIN_USER_AGENT, browser_info=info).get_value(query)
    return f"{url}?{query}&a_bogus={quote(bogus, safe='')}"


def _select_highest_quality_url(video: dict[str, Any]) -> str:
    """The first link of the sharpest stream."""
    urls = _select_highest_quality_urls(video)
    return urls[0] if urls else ""


def _select_highest_quality_urls(video: dict[str, Any]) -> list[str]:
    """Every host's link to the highest-resolution, highest-bitrate stream, watermark-free, in Douyin's order."""

    def links(pa: Any) -> list[str]:
        found: list[str] = []
        for raw in (pa.get("url_list") if isinstance(pa, dict) else None) or []:
            url = strip_watermark_url(str(raw).strip())
            if url and url not in found:
                found.append(url)
        return found

    best: list[str] = []
    best_score: tuple[int, int, int] = (-1, -1, -1)
    for entry in video.get("bit_rate") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("play_addr"), dict):
            continue
        pa = entry["play_addr"]
        urls = links(pa)
        if not urls:
            continue
        score = (int(pa.get("width") or 0) * int(pa.get("height") or 0),
                 int(entry.get("bit_rate") or 0), int(pa.get("data_size") or 0))
        if score > best_score:
            best_score, best = score, urls
    if best:
        return best
    for key in ("play_addr", "play_addr_h264", "play_addr_265"):
        urls = links(video.get(key))
        if urls:
            return urls
    return []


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

    video_urls = _select_highest_quality_urls(video)
    video_url = video_urls[0] if video_urls else ""

    cover = video.get("cover") or video.get("origin_cover") or {}
    cover_list = cover.get("url_list") if isinstance(cover, dict) else None
    cover_url = str(cover_list[0]) if isinstance(cover_list, list) and cover_list else ""

    title = str(item.get("desc") or "").strip()
    play_addr = video.get("play_addr") or {}

    return DouyinVideoMeta(
        douyin_id=douyin_id,
        title=title,
        like_count=like_count,
        duration_sec=duration_sec,
        cover_url=cover_url,
        video_url=video_url,
        video_mirrors=video_urls[1:],
        width=int(video.get("width") or play_addr.get("width") or 0),
        height=int(video.get("height") or play_addr.get("height") or 0),
        create_time=_int(item.get("create_time")),
        author=str(_field(item.get("author"), "nickname")),
        music_title=str(_field(item.get("music"), "title")),
        music_author=str(_field(item.get("music"), "author")),
    )


def _field(obj: Any, key: str) -> Any:
    return (obj.get(key) or "") if isinstance(obj, dict) else ""


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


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


_PARALLEL_MIN_BYTES = 2_000_000
_PARALLEL_PIECE_BYTES = 1024 * 1024  # small pieces, so the faster CDN host ends up doing most of the work
_SLOW_AFTER_SEC = 4.0
_SLOW_BYTES_PER_SEC = 150_000
_PARALLEL_WORKERS = 8
# 4K files run to hundreds of MB, and Douyin's CDN slows each request after a short burst: more
# connections, and pieces small enough to finish within the burst.
_BIG_FILE_BYTES = 100_000_000
_BIG_FILE_WORKERS = 16
_BIG_FILE_PIECE_BYTES = 1024 * 1024


def _download_parallel_ranges(
    final_url: str,
    total_bytes: int,
    headers: dict[str, str],
    dest_path: Path,
    on_progress: Callable[[int, int, float], None] | None = None,
    workers: int = _PARALLEL_WORKERS,
    piece_bytes: int = _PARALLEL_PIECE_BYTES,
    client_factory: Callable[[], httpx.Client] | None = None,
    mirror_url: str = "",
) -> bool:
    """IDM-style work-stealing multi-connection HTTP Range download. A dropped piece resumes where it stopped.

    mirror_url serves the same bytes from another host. Connections start split between the two.
    """
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    sources = [final_url, mirror_url or final_url]
    # Work-stealing pieces, evenly split for files too small to fill them
    step = min(piece_bytes, max(1, (total_bytes + workers - 1) // workers))
    pieces = [
        (start, min(total_bytes - 1, start + step - 1))
        for start in range(0, total_bytes, step)
    ]

    t0 = monotonic()
    progress_lock = Lock()
    state = {"downloaded": 0, "last_report": t0, "last_bytes": 0}
    queue_lock = Lock()
    next_idx = [0]

    def _next_piece() -> tuple[int, int] | None:
        with queue_lock:
            idx = next_idx[0]
            if idx >= len(pieces):
                return None
            next_idx[0] = idx + 1
            return pieces[idx]

    def _make_client() -> httpx.Client:
        if client_factory is not None:
            return client_factory()
        return httpx.Client(timeout=httpx.Timeout(15.0, connect=10.0), follow_redirects=True)

    def _worker(source: int) -> None:
        c = _make_client()
        try:
            # One file handle per worker, because os.pwrite does not exist on Windows.
            with dest_path.open("r+b") as fh:
                while (span := _next_piece()) is not None:
                    offset, end = span
                    failures = 0
                    while offset <= end:
                        resumed_at = offset
                        req_headers = {**headers, "Range": f"bytes={offset}-{end}"}
                        asked_at = monotonic()
                        try:
                            with c.stream("GET", sources[source % 2], headers=req_headers, follow_redirects=True) as resp:
                                if resp.status_code != 206:
                                    raise httpx.HTTPError(f"HTTP {resp.status_code}")
                                fh.seek(offset)
                                for data in resp.iter_bytes(chunk_size=65536):
                                    data = data[: end + 1 - offset]
                                    fh.write(data)
                                    offset += len(data)
                                    if on_progress is not None:
                                        with progress_lock:
                                            state["downloaded"] += len(data)
                                            now = monotonic()
                                            dt = now - state["last_report"]
                                            if dt >= 0.40:
                                                inst_speed = (state["downloaded"] - state["last_bytes"]) / max(dt, 1e-3)
                                                on_progress(state["downloaded"], total_bytes, inst_speed)
                                                state["last_report"] = now
                                                state["last_bytes"] = state["downloaded"]
                                    waited = monotonic() - asked_at
                                    if waited > _SLOW_AFTER_SEC and offset - resumed_at < waited * _SLOW_BYTES_PER_SEC:
                                        # Douyin's CDN sends a fast burst, then slows a request to the video's
                                        # bitrate: ask again for the rest (from the other host when there is one).
                                        break
                            if offset <= end:
                                raise httpx.HTTPError(f"Short read, {end + 1 - offset} bytes missing")
                        except httpx.HTTPError:
                            # Carry on from the last byte received. Only give up when nothing arrives at all.
                            failures = failures + 1 if offset == resumed_at else 0
                            if failures == 4:
                                raise
                            source += 1
                            c.close()
                            c = _make_client()
        except BaseException:
            with queue_lock:
                next_idx[0] = len(pieces)  # The file is lost, so stop the other workers too.
            raise
        finally:
            c.close()

    try:
        with dest_path.open("wb") as fh:
            fh.truncate(total_bytes)
        worker_count = min(workers, len(pieces))
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            futures = [pool.submit(_worker, i) for i in range(worker_count)]
            for fut in futures:
                fut.result()
    except Exception:
        dest_path.unlink(missing_ok=True)
        return False

    if on_progress is not None:
        elapsed = max(monotonic() - t0, 1e-3)
        on_progress(total_bytes, total_bytes, total_bytes / elapsed)
    return dest_path.is_file() and dest_path.stat().st_size == total_bytes


def _probe_ranges(client: httpx.Client, url: str, headers: dict[str, str]) -> tuple[str, int]:
    """(resolved URL, file size), with size 0 when the host cannot serve video ranges.

    Asks for one byte, because some Douyin CDN hosts serve ranges without advertising them in HEAD.
    """
    try:
        with client.stream("GET", url, headers={**headers, "Range": "bytes=0-0"}, follow_redirects=True) as resp:
            content_type = resp.headers.get("content-type", "").lower()
            size = re.fullmatch(r"bytes 0-0/(\d+)", resp.headers.get("content-range", ""))
            if resp.status_code != 206 or not size or "text/html" in content_type or "application/json" in content_type:
                return "", 0
            return str(resp.url), int(size.group(1))
    except httpx.HTTPError:
        return "", 0


def download_direct_stream(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    dest_path: Path,
    on_progress: Callable[[int, int, float], None] | None = None,
) -> bool:
    if not url:
        return False

    final_url, total = _probe_ranges(client, url, headers)
    if total >= _PARALLEL_MIN_BYTES:
        # Douyin's "line" parameter picks the CDN host, and hosts differ a hundredfold in speed.
        mirror_url, mirror_total = "", 0
        if re.search(r"[?&]line=[01]\b", url):
            other = re.sub(r"([?&]line=)([01])\b", lambda m: m[1] + str(1 - int(m[2])), url)
            mirror_url, mirror_total = _probe_ranges(client, other, headers)
        big = total >= _BIG_FILE_BYTES
        if _download_parallel_ranges(
            final_url, total, headers, dest_path, on_progress=on_progress,
            workers=_BIG_FILE_WORKERS if big else _PARALLEL_WORKERS,
            piece_bytes=_BIG_FILE_PIECE_BYTES if big else _PARALLEL_PIECE_BYTES,
            mirror_url=mirror_url if mirror_total == total else "",
        ):
            return True

    return _stream_with_resume(client, url, headers, dest_path, on_progress)


# Pauses before asking a host again for the rest of a file it cut off (as Douyin_TikTok_Download_API does).
_RESUME_WAITS: tuple[float, ...] = (1.0, 2.0, 4.0)


def _stream_with_resume(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    dest_path: Path,
    on_progress: Callable[[int, int, float], None] | None,
) -> bool:
    """One connection; when the host cuts it, ask for the rest, never keeping a short file."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    expected_total = 0
    validator = ""
    t0 = monotonic()
    last_report = t0
    with dest_path.open("wb") as fh:
        for attempt in range(len(_RESUME_WAITS) + 1):
            request_headers = dict(headers)
            if attempt:
                if not expected_total or not validator:
                    break  # nothing proves the rest belongs to the same file
                sleep(_RESUME_WAITS[attempt - 1])
                request_headers.update({"Range": f"bytes={downloaded}-", "If-Range": validator})
            try:
                with client.stream("GET", url, headers=request_headers, follow_redirects=True) as resp:
                    content_type = resp.headers.get("content-type", "").lower()
                    if resp.status_code >= 400 or "text/html" in content_type or "application/json" in content_type:
                        break
                    if attempt:
                        span = re.fullmatch(r"bytes (\d+)-\d+/(\d+)", resp.headers.get("content-range", ""))
                        if resp.status_code != 206 or not span or int(span[1]) != downloaded \
                                or int(span[2]) != expected_total:
                            break  # the host would start over or send another file
                    else:
                        try:
                            expected_total = int(resp.headers.get("content-length") or 0)
                        except ValueError:
                            expected_total = 0
                        validator = resp.headers.get("etag") or resp.headers.get("last-modified") or ""
                    for chunk in resp.iter_bytes():  # as they arrive: a fixed size holds bytes back on a cut
                        if chunk:
                            fh.write(chunk)
                            downloaded += len(chunk)
                            now = monotonic()
                            if on_progress is not None and now - last_report >= 0.35:
                                on_progress(downloaded, expected_total, downloaded / max(now - t0, 1e-3))
                                last_report = now
            except httpx.HTTPError:
                pass
            if downloaded and (not expected_total or downloaded >= expected_total):
                if on_progress is not None:
                    on_progress(downloaded, expected_total or downloaded, downloaded / max(monotonic() - t0, 1e-3))
                return True
            if not downloaded:
                break
    dest_path.unlink(missing_ok=True)
    return False


def download_with_yt_dlp(url: str, dest_path: Path, cookie: str = "") -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("yt-dlp") is None:  # not bundled with the app: say what really failed
        raise DouyinFetchError("Douyin từ chối cả link đã lưu và link mới của video này.")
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
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=300)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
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
        self.interactive = False

    def _api_cookie(self) -> str:
        """The login cookie, or a visitor's when there is none."""
        if self.cookie:
            return self.cookie
        with self._get_client() as client:
            return guest_cookie(client if self._client is not None else None)

    def _headers(self, cookie: str | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": DOUYIN_USER_AGENT,
            "Referer": "https://www.douyin.com/",
            "Accept": "application/json, text/plain, */*",
        }
        cookie = self.cookie if cookie is None else cookie
        if cookie:
            headers["Cookie"] = cookie
        return headers

    @contextmanager
    def _get_client(self) -> Iterator[httpx.Client]:
        if self._client is not None:
            yield self._client
            return
        with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
            yield client

    def _request_json(
        self, url: str, params: dict[str, Any] | None = None, cookie: str | None = None
    ) -> dict[str, Any]:
        try:
            return self._read_json(url, params, cookie)
        except DouyinAuthError:
            if not self.cookie:
                forget_guest_cookie()  # a refused visitor: mint a fresh one next time
            raise

    def _signed_json(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        """A web API call signed with a_bogus, as the login or as a visitor."""
        cookie = self._api_cookie()
        return self._request_json(_signed_web_url(url, params, cookie), cookie=cookie)

    def _read_json(self, url: str, params: dict[str, Any] | None, cookie: str | None) -> dict[str, Any]:
        with self._get_client() as client:
            try:
                resp = client.get(url, params=params, headers=self._headers(cookie))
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
        if self._client is None and (self.cookie or self.interactive):
            canonical_url = f"https://www.douyin.com/user/{quote(sec_uid, safe='')}"
            query = parse_qs(urlparse(profile_url).query)
            profile_params = {key: query[key][0] for key in ("from_tab_name", "vid") if key in query}
            if profile_params:
                canonical_url += "?" + urlencode(profile_params)
            payload = fetch_channel_payload_via_playwright(
                canonical_url,
                cookie=self.cookie,
                interactive=self.interactive,
                limit=limit,
                cursor=cursor,
            )
            if "visible_video_ids" in payload:
                ids = payload["visible_video_ids"]
                videos = []
                resolved = 0
                for video_id in ids:
                    meta = self._fetch_single_via_share_page(video_id)
                    if meta is None:
                        continue
                    resolved += 1
                    if meta.like_count >= min_likes and (
                        max_duration_sec <= 0 or meta.duration_sec <= max_duration_sec
                    ):
                        videos.append(meta)
                if not resolved:
                    raise DouyinFetchError("Không đọc được chi tiết các video đang hiển thị trên kênh.")
                return ChannelFeedPage(
                    videos=videos,
                    notice=f"Douyin chỉ hiển thị danh sách rút gọn. Đã đọc chi tiết {resolved}/{len(ids)} video.",
                )
            return parse_aweme_feed(
                payload,
                min_likes=min_likes,
                max_duration_sec=max_duration_sec,
            )

        payload = self._signed_json(_USER_POST_URL, {
            "sec_user_id": sec_uid, "count": str(limit), "max_cursor": cursor or "0"})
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

        payload = self._signed_json(_VIDEO_DETAIL_URL, {"aweme_id": aweme_id})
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

    def mix_episodes(self, mix_id: str) -> list[dict[str, Any]]:
        """A collection's episodes from Douyin's web API, for when its page cannot be read."""
        items: list[dict[str, Any]] = []
        cursor: Any = 0
        for _ in range(60):  # 20 a page: long enough for any short drama
            payload = self._signed_json(_MIX_AWEME_URL, {
                "mix_id": mix_id, "cursor": str(cursor), "count": "20"})
            if payload.get("status_code") not in (0, None):
                raise DouyinFetchError(f"Douyin không trả danh sách tập (status_code={payload.get('status_code')}).")
            for item in payload.get("aweme_list") or []:
                status = item.get("status") or {}
                items.append(dict(content_id=str(item.get("aweme_id") or ""), title=item.get("desc") or "",
                                  raw=item, is_deleted=status.get("is_delete"),
                                  is_private=status.get("private_status")))
            following = payload.get("cursor")
            if not payload.get("has_more") or following in (None, cursor):
                break
            cursor = following
        return items

    def download_video(
        self,
        meta: DouyinVideoMeta,
        dest_path: Path,
        on_progress: Callable[[int, int, float], None] | None = None,
    ) -> Path:
        for url in self._video_urls(meta):
            with self._get_client() as client:
                for headers in ({"User-Agent": MOBILE_USER_AGENT}, self._headers()):
                    if download_direct_stream(client, url, headers, dest_path, on_progress=on_progress):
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
