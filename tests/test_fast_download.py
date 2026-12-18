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


def test_big_files_use_more_connections_and_bigger_pieces(monkeypatch):
    assert _run(monkeypatch, 400_000_000) == {"workers": 16, "piece_bytes": 4 * 1024 * 1024}


def test_small_files_keep_todays_settings(monkeypatch):
    assert _run(monkeypatch, 20_000_000) == {"workers": cp._PARALLEL_WORKERS, "piece_bytes": cp._PARALLEL_PIECE_BYTES}
