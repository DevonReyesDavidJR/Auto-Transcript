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
