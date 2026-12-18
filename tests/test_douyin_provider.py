from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from backend.models import AppSettings, DouyinVideoMeta
from backend.providers.douyin import get_douyin_provider
from backend.providers.douyin.api_provider import ApiDouyinProvider
from backend.providers.douyin.base import DouyinAuthError, DouyinFetchError
from backend.providers.douyin.cookie_provider import (
    CookieDouyinProvider,
    extract_sec_uid,
    parse_aweme_feed,
)


def test_extract_sec_uid_from_profile_url():
    url = "https://www.douyin.com/user/MS4wLjABAAAA_abc123?vid=123"
    assert extract_sec_uid(url) == "MS4wLjABAAAA_abc123"
    assert extract_sec_uid("https://www.douyin.com/user/MS4wLjABAAAA_xyz/") == "MS4wLjABAAAA_xyz"


def test_extract_sec_uid_invalid_url_raises():
    with pytest.raises(DouyinFetchError):
        extract_sec_uid("https://www.douyin.com/video/123456789")


def test_parse_aweme_feed_filters_slideshows_likes_and_duration():
    payload = {
        "status_code": 0,
        "has_more": 1,
        "max_cursor": "1700000000000",
        "aweme_list": [
            {  # Photo slideshow -> must skip
                "aweme_id": "1",
                "aweme_type": 68,
                "desc": "Photo post",
                "statistics": {"digg_count": 999999},
            },
            {  # Too long (>180s) -> must skip
                "aweme_id": "2",
                "aweme_type": 0,
                "desc": "Long video",
                "statistics": {"digg_count": 100000},
                "video": {"duration": 240000, "play_addr": {"url_list": ["https://v.douyin/2"]}},
            },
            {  # Below min_likes -> must skip
                "aweme_id": "3",
                "aweme_type": 0,
                "desc": "Low likes",
                "statistics": {"digg_count": 500},
                "video": {"duration": 30000, "play_addr": {"url_list": ["https://v.douyin/3"]}},
            },
            {  # Valid short video -> keep
                "aweme_id": "4",
                "aweme_type": 0,
                "desc": "Viral short",
                "statistics": {"digg_count": 120000},
                "video": {
                    "duration": 42000,
                    "cover": {"url_list": ["https://img.douyin/4.jpg"]},
                    "play_addr": {"url_list": ["https://v.douyin/playwm/4.mp4"]},
                },
            },
        ],
    }
    page = parse_aweme_feed(payload, min_likes=50000, max_duration_sec=180)
    assert [v.douyin_id for v in page.videos] == ["4"]
    assert "playwm" not in page.videos[0].video_url
    assert page.videos[0].video_url == "https://v.douyin/play/4.mp4"
    assert page.videos[0].duration_sec == 42.0
    assert page.videos[0].cover_url == "https://img.douyin/4.jpg"
    assert page.has_more is True
    assert page.next_cursor == "1700000000000"

    # Default max_duration_sec=0 disables duration filtering (keeps >180s videos)
    unlimited_page = parse_aweme_feed(payload, min_likes=50000)
    assert [v.douyin_id for v in unlimited_page.videos] == ["2", "4"]


def test_parse_aweme_feed_handles_missing_optional_fields():
    payload = {
        "status_code": 0,
        "has_more": 0,
        "max_cursor": 0,
        "aweme_list": [
            {"aweme_id": "10", "aweme_type": 0},  # Missing video & statistics -> skip safely
            {
                "aweme_id": "11",
                "aweme_type": 0,
                "desc": "No cover",
                "statistics": {"digg_count": 80000},
                "video": {"duration": 15000},
            },
        ],
    }
    page = parse_aweme_feed(payload, min_likes=50000, max_duration_sec=180)
    assert [v.douyin_id for v in page.videos] == ["11"]
    assert page.videos[0].cover_url == ""
    assert page.videos[0].video_url == ""
    assert page.has_more is False
    assert page.next_cursor is None


def test_parse_aweme_feed_raises_auth_error_on_captcha_or_empty_html():
    with pytest.raises(DouyinAuthError):
        parse_aweme_feed("<html><body>verify captcha</body></html>", min_likes=0, max_duration_sec=180)
    with pytest.raises(DouyinAuthError):
        parse_aweme_feed({"status_code": 0, "aweme_list": None}, min_likes=0, max_duration_sec=180)
    with pytest.raises(DouyinAuthError):
        parse_aweme_feed({"status_code": 2154, "status_msg": "login required"}, min_likes=0, max_duration_sec=180)


def test_cookie_provider_fetch_channel_raises_auth_error_on_http_200_html():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, text="<html><body>captcha</body></html>")
    )
    client = httpx.Client(transport=transport)
    provider = CookieDouyinProvider(cookie="sessionid=expired", client=client)

    with pytest.raises(DouyinAuthError):
        provider.fetch_channel_videos("https://www.douyin.com/user/MS4wLjABAAAA_abc", min_likes=1000)


def test_cookie_provider_download_video_falls_back_to_yt_dlp(tmp_path: Path):
    transport = httpx.MockTransport(lambda request: httpx.Response(403, text="Forbidden"))
    client = httpx.Client(transport=transport)
    provider = CookieDouyinProvider(cookie="sessionid=abc", client=client)
    meta = DouyinVideoMeta(
        douyin_id="73123456789",
        title="Test",
        like_count=60000,
        duration_sec=20.0,
        video_url="https://v.douyin/play/73123456789.mp4",
    )
    dest = tmp_path / "video.mp4"

    def fake_run(cmd, check, capture_output, text, **_kwargs):
        assert cmd[0] == "yt-dlp"
        dest.write_bytes(b"fake-mp4-bytes")

    with patch("backend.providers.douyin.cookie_provider.subprocess.run", side_effect=fake_run) as mock_run, \
            patch("backend.providers.douyin.cookie_provider.shutil.which", return_value="/usr/bin/yt-dlp"):
        result = provider.download_video(meta, dest)
        assert result == dest
        assert dest.read_bytes() == b"fake-mp4-bytes"
        assert mock_run.called


def test_without_yt_dlp_the_error_says_douyin_refused(tmp_path: Path):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(403)))
    provider = CookieDouyinProvider(cookie="sessionid=abc", client=client)
    meta = DouyinVideoMeta(douyin_id="7", title="", like_count=0, duration_sec=5, video_url="https://cdn.example/x")
    with patch.object(provider, "fetch_single_video", side_effect=DouyinFetchError("gone")), \
            patch("backend.providers.douyin.cookie_provider.shutil.which", return_value=None), \
            pytest.raises(DouyinFetchError, match="Douyin từ chối"):
        provider.download_video(meta, tmp_path / "v.mp4")


def test_api_provider_fetch_channel_unwraps_data_and_filters():
    payload = {
        "code": 200,
        "data": {
            "status_code": 0,
            "has_more": 0,
            "max_cursor": "0",
            "aweme_list": [
                {
                    "aweme_id": "99",
                    "aweme_type": 0,
                    "desc": "API video",
                    "statistics": {"digg_count": 75000},
                    "video": {
                        "duration": 25000,
                        "play_addr": {"url_list": ["https://v.douyin/playwm/99.mp4"]},
                    },
                }
            ],
        },
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    client = httpx.Client(transport=transport)
    provider = ApiDouyinProvider(
        base_url="https://api.example.com",
        api_key="secret-key",
        client=client,
    )

    page = provider.fetch_channel_videos("https://www.douyin.com/user/MS4wLjABAAAA_abc", min_likes=50000)
    assert [v.douyin_id for v in page.videos] == ["99"]
    assert page.videos[0].video_url == "https://v.douyin/play/99.mp4"


def test_api_provider_fetch_single_video_resolves_short_link():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "v.douyin.com":
            return httpx.Response(
                302,
                headers={"Location": "https://www.douyin.com/video/7312345678901234567"},
            )
        if request.url.host == "www.douyin.com":
            return httpx.Response(200, text="ok")
        assert request.url.params.get("aweme_id") == "7312345678901234567"
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {
                    "aweme_detail": {
                        "aweme_id": "7312345678901234567",
                        "aweme_type": 0,
                        "desc": "Short link video",
                        "statistics": {"digg_count": 90000},
                        "video": {
                            "duration": 30000,
                            "play_addr": {"url_list": ["https://v.douyin/playwm/7312345678901234567.mp4"]},
                        },
                    }
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = ApiDouyinProvider(base_url="https://api.example.com", api_key="secret", client=client)
    meta = provider.fetch_single_video("https://v.douyin.com/iShortLink/")
    assert meta.douyin_id == "7312345678901234567"
    assert meta.video_url == "https://v.douyin/play/7312345678901234567.mp4"


def test_api_provider_raises_on_non_200_envelope_code():
    auth_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"code": 401, "message": "Invalid key", "data": None},
            )
        )
    )
    auth_provider = ApiDouyinProvider(base_url="https://api.example.com", api_key="bad", client=auth_client)
    with pytest.raises(DouyinAuthError, match="API key"):
        auth_provider.fetch_channel_videos("https://www.douyin.com/user/MS4wLjABAAAA_abc", min_likes=0)

    err_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"code": 500, "message": "Upstream error", "data": None},
            )
        )
    )
    err_provider = ApiDouyinProvider(base_url="https://api.example.com", api_key="ok", client=err_client)
    with pytest.raises(DouyinFetchError, match="Upstream error"):
        err_provider.fetch_single_video("https://www.douyin.com/video/7312345678901234567")


def test_get_douyin_provider_factory():
    cookie_provider = get_douyin_provider(AppSettings(douyin_provider="cookie", douyin_cookie="a=b"))
    assert isinstance(cookie_provider, CookieDouyinProvider)

    api_provider = get_douyin_provider(
        AppSettings(
            douyin_provider="api",
            douyin_api_base_url="https://api.example.com",
            douyin_api_key="key123",
        )
    )
    assert isinstance(api_provider, ApiDouyinProvider)

    with pytest.raises(ValueError):
        get_douyin_provider(AppSettings(douyin_provider="unknown"))


def test_cookie_provider_fetch_single_video_via_iesdouyin_router_data():
    html = (
        '<script>window._ROUTER_DATA = {"loaderData": {"video_(id)/page": {"videoInfoRes": {"item_list": ['
        '{"aweme_id": "7713915416690707766", "aweme_type": 0, "desc": "BBQ clip", '
        '"statistics": {"digg_count": 3518}, "video": {"duration": 180267, '
        '"cover": {"url_list": ["https://img.douyin/cover.jpg"]}, '
        '"play_addr": {"url_list": ["https://aweme.snssdk.com/aweme/v1/playwm/?video_id=abc"]}}}'
        ']}}}}</script>'
    )
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=html))
    provider = CookieDouyinProvider(cookie="", client=httpx.Client(transport=transport))
    meta = provider.fetch_single_video("https://www.douyin.com/jingxuan?modal_id=7713915416690707766")
    assert meta.douyin_id == "7713915416690707766"
    assert meta.title == "BBQ clip"
    assert meta.like_count == 3518
    assert "playwm" not in meta.video_url
    assert meta.video_url == "https://aweme.snssdk.com/aweme/v1/play/?video_id=abc"


def test_cookie_provider_test_connection_via_self_web_page():
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, text='<html>"isLogin":true,"secUid":"MS4w"</html>')
    )
    provider = CookieDouyinProvider(cookie="ttwid=ok; sessionid=ok", client=httpx.Client(transport=transport))
    assert provider.test_connection() is True


def test_cookie_provider_uses_playwright_for_real_channel_scan():
    payload = {
        "status_code": 0,
        "has_more": 1,
        "max_cursor": "1700000001",
        "aweme_list": [
            {
                "aweme_id": "7713915416690707766",
                "aweme_type": 0,
                "desc": "Channel clip",
                "statistics": {"digg_count": 65000},
                "video": {
                    "duration": 90000,
                    "play_addr": {"url_list": ["https://v.douyin/playwm/771.mp4"]},
                },
            }
        ],
    }
    provider = CookieDouyinProvider(cookie="ttwid=ok; sessionid=ok")
    with patch(
        "backend.providers.douyin.cookie_provider.fetch_channel_payload_via_playwright",
        return_value=payload,
    ) as mock_pw:
        page = provider.fetch_channel_videos(
            "https://www.douyin.com/user/MS4wLjABAAAA_test",
            min_likes=50000,
        )

    mock_pw.assert_called_once()
    assert [v.douyin_id for v in page.videos] == ["7713915416690707766"]
    assert page.videos[0].video_url == "https://v.douyin/play/771.mp4"


def test_cookie_provider_accepts_netscape_cookies_txt_format():
    netscape = (
        "# Netscape HTTP Cookie File\n"
        "www.douyin.com\tFALSE\t/user\tFALSE\t0\t\tdouyin.com\n"
        ".douyin.com\tTRUE\t/\tTRUE\t1828497055\tttwid\tabc123\n"
        ".douyin.com\tTRUE\t/\tTRUE\t1802575467\tsessionid\txyz789\n"
    )
    provider = CookieDouyinProvider(cookie=netscape)
    assert provider.cookie == "ttwid=abc123; sessionid=xyz789"


def test_parse_aweme_item_picks_highest_resolution_bit_rate_and_upgrades_ratio():
    from backend.providers.douyin.cookie_provider import parse_aweme_item, strip_watermark_url

    assert (
        strip_watermark_url("https://aweme.snssdk.com/aweme/v1/playwm/?ratio=720p&video_id=abc")
        == "https://aweme.snssdk.com/aweme/v1/play/?ratio=1080p&video_id=abc"
    )

    item = {
        "aweme_id": "7713915416690707766",
        "aweme_type": 0,
        "desc": "4K clip",
        "statistics": {"digg_count": 50000},
        "video": {
            "duration": 30000,
            "play_addr": {"url_list": ["https://v.douyin/playwm/720p.mp4"]},
            "bit_rate": [
                {
                    "bit_rate": 1500000,
                    "play_addr": {"width": 1280, "height": 720, "data_size": 5000000, "url_list": ["https://v.douyin/720.mp4"]},
                },
                {
                    "bit_rate": 12000000,
                    "play_addr": {"width": 3840, "height": 2160, "data_size": 45000000, "url_list": ["https://v.douyin/4k.mp4"]},
                },
                {
                    "bit_rate": 4500000,
                    "play_addr": {"width": 1920, "height": 1080, "data_size": 15000000, "url_list": ["https://v.douyin/1080.mp4"]},
                },
            ],
        },
    }
    meta = parse_aweme_item(item)
    assert meta is not None
    assert meta.video_url == "https://v.douyin/4k.mp4"


def test_scan_visible_channel_posts_applies_saved_filters(monkeypatch):
    provider = CookieDouyinProvider(cookie="sessionid=ok")
    monkeypatch.setattr(
        "backend.providers.douyin.cookie_provider.fetch_channel_payload_via_playwright",
        lambda *args, **kwargs: {"visible_video_ids": ["1", "2", "3", "4"]},
    )
    posts = {
        str(i): DouyinVideoMeta(douyin_id=str(i), title="clip", like_count=likes, duration_sec=duration)
        for i, likes, duration in [(1, 100, 30), (2, 99, 10), (3, 200, 31)]
    }
    monkeypatch.setattr(provider, "_fetch_single_via_share_page", posts.get)
    page = provider.fetch_channel_videos("https://www.douyin.com/user/test", 100, 30)
    assert [video.douyin_id for video in page.videos] == ["1"]
    assert "3/4" in page.notice
    assert not page.has_more
    assert page.next_cursor is None


def test_channel_verification_waits_only_in_visible_browser(monkeypatch):
    from unittest.mock import MagicMock
    from backend.providers.douyin import cookie_provider as module
    from backend.providers.douyin.base import DouyinVerificationRequired

    profile = "https://www.douyin.com/user/demo"
    playwright = MagicMock()
    monkeypatch.setattr("playwright.sync_api.sync_playwright", lambda: playwright)
    launch = playwright.__enter__.return_value.chromium.launch
    page = launch.return_value.new_context.return_value.new_page.return_value
    page.url = profile
    page.title.return_value = "验证码中间页"
    with pytest.raises(DouyinVerificationRequired):
        module.fetch_channel_payload_via_playwright(profile, "")
    assert launch.call_args.kwargs["headless"] is True

    page.title.side_effect = ["验证码中间页", "demo", "demo"]
    page.locator.return_value.count.return_value = 1
    page.locator.return_value.evaluate_all.return_value = ["/video/123"]
    monkeypatch.setattr(module, "monotonic", iter(range(0, 60, 2)).__next__)
    result = module.fetch_channel_payload_via_playwright(profile, "", interactive=True)
    assert launch.call_args.kwargs["headless"] is False
    assert result == {"visible_video_ids": ["123"]}

    page.title.side_effect = None
    page.title.return_value = "demo"
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.evaluate_all.return_value = []
    monkeypatch.setattr(module, "monotonic", iter([0, 13]).__next__)
    with pytest.raises(DouyinFetchError, match="chưa trả danh sách"):
        module.fetch_channel_payload_via_playwright(profile, "")


def test_download_direct_stream_reports_realtime_progress(tmp_path: Path):
    from backend.providers.douyin.cookie_provider import download_direct_stream

    payload = b"x" * 200_000
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            content=payload,
            headers={"content-type": "video/mp4", "content-length": str(len(payload))},
        )
    )
    events: list[tuple[int, int, float]] = []
    dest = tmp_path / "dl.mp4"
    with httpx.Client(transport=transport) as client:
        ok = download_direct_stream(
            client,
            "https://v.douyin/play/1.mp4",
            {"User-Agent": "UA"},
            dest,
            on_progress=lambda done, total, speed: events.append((done, total, speed)),
        )
    assert ok is True
    assert events and events[-1][0] == len(payload) and events[-1][1] == len(payload) and events[-1][2] > 0


def test_parallel_range_download_reassembles_exact_bytes(tmp_path: Path):
    from backend.providers.douyin.cookie_provider import _download_parallel_ranges

    # Deterministic 100 KB payload split across 4 parallel HTTP Range workers
    payload = bytes((i % 251) for i in range(100_000))
    seen_ranges: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        rng = request.headers.get("range", "")
        seen_ranges.append(rng)
        start_s, end_s = rng.replace("bytes=", "").split("-", 1)
        start, end = int(start_s), int(end_s)
        return httpx.Response(206, content=payload[start : end + 1])

    events: list[tuple[int, int, float]] = []
    dest = tmp_path / "parallel.mp4"
    ok = _download_parallel_ranges(
        "https://cdn.example/video.mp4",
        len(payload),
        {"User-Agent": "UA"},
        dest,
        on_progress=lambda d, t, s: events.append((d, t, s)),
        workers=4,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert ok is True
    assert len(seen_ranges) == 4
    assert dest.read_bytes() == payload
    assert events and events[-1][0] == len(payload) and events[-1][1] == len(payload)


def test_direct_stream_resumes_dropped_pieces_without_advertised_ranges(tmp_path: Path, monkeypatch):
    from backend.providers.douyin import cookie_provider as module

    payload = bytes(i % 251 for i in range(100_000))
    asked: list[tuple[int, int]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        start, end = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        asked.append((start, end))
        body = payload[start : end + 1]
        if len(body) > 10_000:
            body = body[:7_000]  # the CDN drops the connection part way
        return httpx.Response(206, content=body, headers={
            "content-type": "video/mp4", "content-range": f"bytes {start}-{end}/{len(payload)}"})

    real_client = httpx.Client
    monkeypatch.setattr(module, "_PARALLEL_MIN_BYTES", 1)
    monkeypatch.setattr(module.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    dest = tmp_path / "v.mp4"
    with module.httpx.Client() as client:
        assert module.download_direct_stream(client, "https://cdn.example/v.mp4", {}, dest)
    assert dest.read_bytes() == payload
    assert (7_000, 12_499) in asked  # carried on from the last byte, not from the start of the piece


def test_download_refreshes_an_expired_link_before_yt_dlp(tmp_path: Path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(403)
        return httpx.Response(200, content=b"video", headers={"content-type": "video/mp4"})

    provider = CookieDouyinProvider(client=httpx.Client(transport=httpx.MockTransport(handler)))
    meta = DouyinVideoMeta(douyin_id="71", title="", like_count=0, duration_sec=5, video_url="https://cdn.example/old")
    monkeypatch.setattr(provider, "fetch_single_video",
                        lambda url: meta.model_copy(update={"video_url": "https://cdn.example/new"}))
    dest = provider.download_video(meta, tmp_path / "v.mp4")
    assert dest.read_bytes() == b"video"


def test_crawling_host_hands_its_pieces_to_the_other_line(tmp_path: Path, monkeypatch):
    from backend.providers.douyin import cookie_provider as module

    payload = bytes(i % 251 for i in range(300_000))
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        line = request.url.params["line"]
        start, end = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        if end:
            hosts.append(line)
        body = payload[start : end + 1]
        return httpx.Response(206, content=body if line == "1" else body[:1], headers={
            "content-type": "video/mp4", "content-range": f"bytes {start}-{end}/{len(payload)}"})

    real_client = httpx.Client
    monkeypatch.setattr(module, "_PARALLEL_MIN_BYTES", 1)
    monkeypatch.setattr(module.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    dest = tmp_path / "v.mp4"
    with module.httpx.Client() as client:
        assert module.download_direct_stream(client, "https://cdn.example/play?line=0&id=7", {}, dest)
    assert dest.read_bytes() == payload
    assert hosts.count("1") >= 8 > hosts.count("0")
