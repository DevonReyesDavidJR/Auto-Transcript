from contextlib import contextmanager

import pytest

from backend.models import AppSettings, DouyinVideoMeta
from backend.providers.douyin import discovery
from backend.providers.douyin.base import DouyinNoResults, DouyinVerificationRequired
from backend.providers.douyin.cookie_provider import parse_aweme_item


def test_parse_keeps_publish_time_author_and_music():
    meta = parse_aweme_item({
        "aweme_id": "1", "desc": "x", "create_time": 1766000000,
        "author": {"nickname": "周深"}, "music": {"title": "大鱼", "author": "周深"},
        "video": {"duration": 200000, "width": 1920, "height": 1080, "play_addr": {"url_list": ["https://a"]}},
    })
    assert (meta.create_time, meta.author, meta.music_title, meta.music_author) == (1766000000, "周深", "大鱼", "周深")


def _meta(i):
    return DouyinVideoMeta(douyin_id=str(i), title=str(i), like_count=1, duration_sec=60)


def _fake(monkeypatch, fail=None, empty=(), broken=None):
    opened, asked = [], []

    class FakeBrowser:
        def search(self, keyword, limit=30, days=0):
            asked.append((keyword, limit, days))
            if keyword == fail:
                raise DouyinVerificationRequired("xác minh")
            if keyword in empty:
                raise DouyinNoResults(f"không trả kết quả cho {keyword}, có thể cần xác minh")
            if keyword == broken:
                raise discovery.BrowserError("Timeout 35000ms exceeded")
            return [_meta(keyword)]

    @contextmanager
    def browser(self):
        opened.append(1)
        yield FakeBrowser()

    monkeypatch.setattr(discovery.Discovery, "_browser", browser)
    return opened, asked


def test_search_many_uses_one_browser_and_keeps_results_on_verification(monkeypatch, tmp_path):
    opened, asked = _fake(monkeypatch, fail="b")
    found, missed, problem = discovery.Discovery(AppSettings(), tmp_path).search_many(["a", "b", "c"], 7)
    assert list(found) == ["a"] and found["a"][0].douyin_id == "a"
    assert missed == ["b", "c"] and "xác minh" in problem
    assert opened == [1] and asked[0] == ("a", 30, 7)


def test_search_many_stops_starting_keywords_after_budget(monkeypatch, tmp_path):
    _fake(monkeypatch)
    ticks = iter([0, 0, 700, 700, 700])
    found, missed, problem = discovery.Discovery(AppSettings(), tmp_path).search_many(
        ["a", "b", "c"], 7, clock=lambda: next(ticks))
    assert list(found) == ["a"] and missed == ["b", "c"]


def test_search_many_waits_for_the_shared_browser_lock(monkeypatch, tmp_path):
    _fake(monkeypatch)
    assert discovery.BROWSER_LOCK.acquire(blocking=False)
    try:
        import threading
        done = []
        t = threading.Thread(target=lambda: done.append(
            discovery.Discovery(AppSettings(), tmp_path).search_many(["a"], 7)))
        t.start()
        t.join(0.3)
        assert not done
    finally:
        discovery.BROWSER_LOCK.release()
    t.join(2)
    assert done


def test_search_many_keeps_earlier_results_when_the_browser_fails(monkeypatch, tmp_path):
    _fake(monkeypatch, broken="b")
    found, missed, problem = discovery.Discovery(AppSettings(), tmp_path).search_many(["a", "b", "c"], 7)
    assert list(found) == ["a"] and missed == ["b", "c"] and problem


def test_search_many_skips_a_keyword_with_no_results(monkeypatch, tmp_path):
    _fake(monkeypatch, empty={"b"})
    found, missed, problem = discovery.Discovery(AppSettings(), tmp_path).search_many(["a", "b", "c"], 7)
    assert list(found) == ["a", "c"] and missed == [] and "b" in problem


def test_search_many_stops_after_two_empty_keywords_in_a_row(monkeypatch, tmp_path):
    _fake(monkeypatch, empty={"b", "c"})
    found, missed, problem = discovery.Discovery(AppSettings(), tmp_path).search_many(["a", "b", "c", "d"], 7)
    assert list(found) == ["a"] and missed == ["c", "d"] and "xác minh" in problem
