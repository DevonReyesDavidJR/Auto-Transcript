from pathlib import Path

from backend.providers.douyin import cookie_provider as cp


def _run(monkeypatch, total):
    asked = {}
    monkeypatch.setattr(cp, "_probe_ranges", lambda client, url, headers: (url, total))

    def parallel(url, size, headers, dest, on_progress=None, workers=cp._PARALLEL_WORKERS,
                 piece_bytes=cp._PARALLEL_PIECE_BYTES, client_factory=None, mirror_url=""):
        asked.update(workers=workers, piece_bytes=piece_bytes)
        return True

    monkeypatch.setattr(cp, "_download_parallel_ranges", parallel)
    assert cp.download_direct_stream(None, "https://v/x.mp4", {}, Path("x.mp4"))
    return asked


def test_big_files_use_more_connections_and_pieces_within_the_burst(monkeypatch):
    assert _run(monkeypatch, 400_000_000) == {"workers": 16, "piece_bytes": 1024 * 1024}


def test_small_files_keep_todays_settings(monkeypatch):
    assert _run(monkeypatch, 20_000_000) == {"workers": cp._PARALLEL_WORKERS, "piece_bytes": cp._PARALLEL_PIECE_BYTES}


def test_a_crawling_request_is_asked_again_even_with_one_host(tmp_path, monkeypatch):
    import time

    import httpx

    payload = bytes(i % 251 for i in range(4_000_000))
    asked: dict[int, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        start, end = map(int, request.headers["range"].removeprefix("bytes=").split("-"))
        body = payload[start : end + 1]
        if end:  # not the size probe
            asked[start] = asked.get(start, 0) + 1
        headers = {"content-type": "video/mp4", "content-range": f"bytes {start}-{end}/{len(payload)}"}
        if end and start == 0 and asked[start] == 1:
            def paced():  # Douyin's CDN: a short burst, then the request crawls
                yield body[:70_000]
                time.sleep(0.2)
                yield body[70_000:140_000]
                time.sleep(3)
                yield body[140_000:]
            return httpx.Response(206, content=paced(), headers=headers)
        return httpx.Response(206, content=body, headers=headers)

    real_client = httpx.Client
    monkeypatch.setattr(cp, "_PARALLEL_MIN_BYTES", 1)
    monkeypatch.setattr(cp, "_SLOW_AFTER_SEC", 0.1)
    monkeypatch.setattr(cp, "_SLOW_BYTES_PER_SEC", 2_000_000)
    monkeypatch.setattr(cp.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    dest = tmp_path / "v.mp4"
    began = time.monotonic()
    with cp.httpx.Client() as client:
        assert cp.download_direct_stream(client, "https://cdn.example/play?id=7", {}, dest)
    assert dest.read_bytes() == payload
    assert 131_072 in asked  # the slow request was dropped and the rest asked for again
    assert time.monotonic() - began < 2.5  # waiting out the slow request takes over 3 s


def test_every_mirror_of_the_sharpest_stream_is_kept():
    video = {"bit_rate": [
        {"bit_rate": 900, "play_addr": {"width": 1080, "height": 1920,
                                        "url_list": ["https://a/playwm/1", "https://b/play/1", "https://a/playwm/1"]}},
        {"bit_rate": 300, "play_addr": {"width": 720, "height": 1280, "url_list": ["https://c/play/2"]}},
    ]}
    assert cp._select_highest_quality_urls(video) == ["https://a/play/1", "https://b/play/1"]


def test_download_tries_the_saved_links_mirrors_before_asking_for_a_new_link(tmp_path, monkeypatch):
    from backend.models import DouyinVideoMeta

    tried = []

    def fake(client, url, headers, dest, on_progress=None):
        tried.append(url)
        if url == "https://b/play/1":
            dest.write_bytes(b"ok")
            return True
        return False

    monkeypatch.setattr(cp, "download_direct_stream", fake)
    provider = cp.CookieDouyinProvider(cookie="")
    monkeypatch.setattr(provider, "fetch_single_video", lambda url: (_ for _ in ()).throw(AssertionError("no new link")))
    meta = DouyinVideoMeta(douyin_id="7", title="", like_count=0, duration_sec=5,
                           video_url="https://a/play/1", video_mirrors=["https://b/play/1"])
    provider.download_video(meta, tmp_path / "v.mp4")
    assert tried[0] == "https://a/play/1" and "https://b/play/1" in tried


def _cut_once(body, cut_at, etag='"v1"', honour_range=True):
    import httpx

    calls = []

    def handler(request):
        calls.append(dict(request.headers))
        if request.method == "HEAD" or "range" in request.headers and request.headers["range"] == "bytes=0-0":
            return httpx.Response(200, headers={"content-length": str(len(body))})  # no ranges: single stream
        rng = request.headers.get("range")
        if rng and honour_range:
            start = int(rng.split("=")[1].rstrip("-"))
            return httpx.Response(206, content=body[start:], headers={
                "content-range": f"bytes {start}-{len(body) - 1}/{len(body)}", "etag": etag})

        def cut():
            yield body[:cut_at]
            raise httpx.ReadError("connection reset")

        return httpx.Response(200, content=cut(), headers={"content-length": str(len(body)), "etag": etag})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_a_cut_single_stream_is_resumed_from_where_it_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "_RESUME_WAITS", (0, 0, 0))
    body = bytes(range(256)) * 40
    client, calls = _cut_once(body, 3000)
    dest = tmp_path / "v.mp4"
    assert cp.download_direct_stream(client, "https://cdn/v.mp4", {}, dest)
    assert dest.read_bytes() == body
    resumed = [c for c in calls if c.get("range") == "bytes=3000-"]
    assert resumed and resumed[0].get("if-range") == '"v1"'


def test_a_cut_stream_the_server_cannot_resume_is_a_failure_not_a_short_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "_RESUME_WAITS", (0, 0, 0))
    body = bytes(range(256)) * 40
    client, _ = _cut_once(body, 3000, honour_range=False)
    dest = tmp_path / "v.mp4"
    assert not cp.download_direct_stream(client, "https://cdn/v.mp4", {}, dest)
    assert not dest.exists()
