from contextlib import contextmanager
from pathlib import Path

import pytest

from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta
from backend.music_service import MusicFilter, MusicService

NOW = 1_800_000_000
DAY = 86400


def meta(i, likes=50000, dur=200, age_days=1, w=1920, h=1080, title="现场", music="大鱼", singer="周深"):
    return DouyinVideoMeta(douyin_id=str(i), title=title, like_count=likes, duration_sec=dur, width=w, height=h,
                           create_time=NOW - age_days * DAY, music_title=music, music_author=singer)


class Store:
    def __init__(self):
        self.values = {}

    def set(self, **kw):
        self.values.update(kw)

    def state(self):
        return dict(self.values)


class Source:
    def __init__(self, found, missed=(), problem="", fail=()):
        self.found, self.missed, self.problem, self.fail = found, list(missed), problem, set(fail)
        self.downloads = []

    def search_many(self, keywords, days, **kw):
        return self.found, self.missed, self.problem

    def download_video(self, meta, dest, on_progress=None):
        douyin_id = meta.douyin_id
        self.downloads.append(douyin_id)
        if douyin_id in self.fail:
            dest.with_suffix(".part").write_bytes(b"half")
            raise RuntimeError("mạng lỗi")
        dest.write_bytes(b"video-" + douyin_id.encode())
        return dest


class Studio:
    def __init__(self, source):
        self.store = Store()
        self._source = source

    def source(self, interactive=False):
        return self._source


class Queue:
    @contextmanager
    def turn(self, key, on_wait=None):
        yield


def service(tmp_path, source, monkeypatch=None):
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    db.save_settings(db.get_settings().model_copy(update={"output_dir": str(tmp_path / "out")}))
    return MusicService(db, paths, Studio(source), Queue(), now=lambda: NOW, provider=lambda: source)


def test_run_filters_and_reports_counts(tmp_path):
    src = Source({"现场": [meta(1), meta(2, age_days=10), meta(3, likes=500), meta(4, dur=20)]})
    svc = service(tmp_path, src)
    svc.run()
    st = svc.status()
    assert [i.douyin_id for i in st.items] == ["1"]
    assert "1 quá cũ" in st.message and "1 ít like" in st.message and "1 không hợp độ dài" in st.message
    assert st.items[0].name == "周深 - 大鱼（现场）"


def test_old_videos_are_dropped_even_if_douyin_returns_them(tmp_path):
    svc = service(tmp_path, Source({"现场": [meta(1, age_days=31)]}))
    svc.save(MusicFilter(days=30))
    svc.run()
    assert svc.status().items == []


def test_landscape_first_then_likes(tmp_path):
    svc = service(tmp_path, Source({"现场": [meta(1, likes=90000, w=1080, h=1920), meta(2, likes=20000),
                                             meta(3, likes=60000)]}))
    svc.run()
    assert [(i.douyin_id, i.landscape) for i in svc.status().items] == [("3", True), ("2", True), ("1", False)]


def test_verification_keeps_results_found_so_far(tmp_path):
    svc = service(tmp_path, Source({"现场": [meta(1)]}, ["AI翻唱"], "Douyin yêu cầu xác minh"))
    svc.run()
    st = svc.status()
    assert [i.douyin_id for i in st.items] == ["1"] and st.needs_verification
    assert "Chưa tìm: AI翻唱" in st.message


def test_edited_name_survives_a_new_run(tmp_path):
    svc = service(tmp_path, Source({"现场": [meta(1)]}))
    svc.run()
    svc.rename("1", "我的名字")
    svc.run()
    assert svc.status().items[0].name == "我的名字"


def test_ai_music_is_listed_without_a_label(tmp_path):
    svc = service(tmp_path, Source({"AI翻唱": [meta(1, title="AI孙燕姿翻唱", music="晴天", singer="孙燕姿")]}))
    svc.run()
    item = svc.status().items[0]
    assert item.name == "孙燕姿 - 晴天" and "ai" not in item.model_dump()


def test_download_moves_landscape_and_pads_portrait(tmp_path, monkeypatch):
    import backend.music_service as ms

    padded = []

    def pad(src, dest):
        padded.append(src.name)
        dest.write_bytes(b"padded")
        return dest

    monkeypatch.setattr(ms, "pad_to_landscape", pad)
    monkeypatch.setattr(ms, "_probe_video_dimensions",
                        lambda p: (1080, 1920) if p.read_bytes() == b"video-2" else (1920, 1080))
    src = Source({"现场": [meta(1), meta(2, w=1080, h=1920, music="晴天", singer="周杰伦")]})
    svc = service(tmp_path, src)
    svc.run()
    svc.download(["1", "2"], {})
    folder = tmp_path / "out" / "Nhạc Trung"
    assert (folder / "周深 - 大鱼（现场）.mp4").read_bytes() == b"video-1"
    assert (folder / "周杰伦 - 晴天（现场）.mp4").read_bytes() == b"padded" and padded == ["2.mp4"]
    assert svc.status().items == []
    done = svc.status(show_downloaded=True).items
    assert {i.status for i in done} == {"done"} and all(i.path for i in done)


def test_failed_download_marks_error_and_continues(tmp_path, monkeypatch):
    import backend.music_service as ms

    monkeypatch.setattr(ms, "_probe_video_dimensions", lambda p: (1920, 1080))
    src = Source({"现场": [meta(1), meta(2, music="晴天", singer="周杰伦")]}, fail={"1"})
    svc = service(tmp_path, src)
    svc.run()
    svc.download(["1", "2"], {"2": "自己的名字"})
    items = {i.douyin_id: i for i in svc.status(show_downloaded=True).items}
    assert items["1"].status == "error" and "mạng lỗi" in items["1"].error
    assert items["2"].status == "done" and items["2"].path.endswith("自己的名字.mp4")
    folder = tmp_path / "out" / "Nhạc Trung"
    assert sorted(p.name for p in folder.iterdir()) == ["自己的名字.mp4"]


def test_rows_the_current_filter_rejects_are_hidden(tmp_path):
    src = Source({"现场": [meta(1, age_days=1), meta(2, age_days=20)]})
    svc = service(tmp_path, src)
    svc.save(MusicFilter(days=30))
    svc.run()
    assert {i.douyin_id for i in svc.status().items} == {"1", "2"}
    svc.save(MusicFilter(days=7))
    assert [i.douyin_id for i in svc.status().items] == ["1"]
    svc.save(MusicFilter(days=30, min_likes=60000))
    assert svc.status().items == []


def test_a_failed_copy_leaves_no_file_under_the_final_name(tmp_path, monkeypatch):
    import backend.music_service as ms
    svc = service(tmp_path, Source({"现场": [meta(1)]}))
    svc.run()
    monkeypatch.setattr(ms, "_probe_video_dimensions", lambda p: (1920, 1080))

    def half_copy(src, dst, *a, **k):
        Path(dst).write_bytes(b"half")
        raise OSError("ổ đĩa đầy")

    monkeypatch.setattr(ms.shutil, "copyfile", half_copy)
    monkeypatch.setattr(ms.shutil, "copy2", half_copy)
    svc.download(["1"], {})
    assert svc.status(show_downloaded=True).items[0].status == "error"
    assert list(svc.folder().iterdir()) == []


def test_download_uses_the_cookie_downloader_with_the_found_link(tmp_path, monkeypatch):
    """Kho video's downloader (saved link, then a fresh one, then yt-dlp), not the public share page."""
    import backend.music_service as ms

    monkeypatch.setattr(ms, "_probe_video_dimensions", lambda p: (1920, 1080))
    found = meta(1).model_copy(update={"video_url": "https://v.douyin/clean.mp4"})
    src = Source({"现场": [found]})
    got = []

    class Provider:
        def download_video(self, m, dest, on_progress=None):
            got.append(m.video_url)
            dest.write_bytes(b"v")
            return dest

    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    db.save_settings(db.get_settings().model_copy(update={"output_dir": str(tmp_path / "out")}))
    monkeypatch.setattr(ms, "get_douyin_provider", lambda settings: Provider())
    svc = MusicService(db, paths, Studio(src), Queue(), now=lambda: NOW)
    svc.run()
    svc.download(["1"], {})
    assert got == ["https://v.douyin/clean.mp4"]
    assert svc.status(show_downloaded=True).items[0].status == "done"


class LinkProvider:
    def __init__(self, found):
        self.found, self.asked = found, []

    def fetch_single_video(self, url):
        self.asked.append(url)
        return self.found


def test_a_pasted_link_becomes_a_card_whatever_the_filter(tmp_path):
    old = meta(9, likes=3, age_days=200, music="晴天", singer="周杰伦")
    svc = service(tmp_path, Source({}))
    links = LinkProvider(old)
    svc.provider = lambda: links
    item = svc.add_link("7.4 复制打开抖音 https://v.douyin.com/abc/ 看看")
    assert links.asked == ["https://v.douyin.com/abc/"]
    assert item.douyin_id == "9" and item.name == "周杰伦 - 晴天（现场）" and item.status == "new"
    assert [i.douyin_id for i in svc.status().items] == ["9"]


def test_a_pasted_link_without_a_link_is_refused(tmp_path):
    svc = service(tmp_path, Source({}))
    import pytest
    with pytest.raises(ValueError, match="link"):
        svc.add_link("không có gì")


def test_download_progress_is_shown_on_the_card(tmp_path, monkeypatch):
    import backend.music_service as ms

    monkeypatch.setattr(ms, "_probe_video_dimensions", lambda p: (1920, 1080))
    svc = service(tmp_path, Source({"现场": [meta(1)]}))
    svc.run()
    seen = []

    class Provider:
        def download_video(self, m, dest, on_progress=None):
            on_progress(50_000_000, 200_000_000, 12_500_000.0)
            item = svc.status().items[0]
            seen.append((item.status, item.downloaded_bytes, item.total_bytes, item.speed_bps))
            dest.write_bytes(b"v")
            return dest

    svc.provider = lambda: Provider()
    svc.download(["1"], {})
    assert seen == [("downloading", 50_000_000, 200_000_000, 12_500_000.0)]
    done = svc.status(show_downloaded=True).items[0]
    assert done.status == "done" and done.total_bytes == 0


class Refused(Source):
    """Douyin refuses the cookie downloader's links; the browser (Series' downloader) still works."""

    def __init__(self, found, browser_fails=False):
        super().__init__(found)
        self.browser_fails, self.browser = browser_fails, []

    def download_video(self, meta, dest, on_progress=None):
        from backend.providers.douyin.base import DouyinFetchError
        raise DouyinFetchError("yt-dlp fallback failed for x: [Errno 2] No such file or directory: 'yt-dlp'")

    def download(self, douyin_id, dest, on_progress=None):
        from backend.providers.douyin.base import DouyinFetchError
        self.browser.append(douyin_id)
        if self.browser_fails:
            raise DouyinFetchError("Không có luồng video sạch")
        on_progress(5, 10, 1.0)
        dest.write_bytes(b"browser-" + douyin_id.encode())


def test_a_refused_download_is_fetched_through_the_browser(tmp_path, monkeypatch):
    import backend.music_service as ms

    monkeypatch.setattr(ms, "_probe_video_dimensions", lambda p: (3840, 2160))
    src = Refused({"现场": [meta(1)]})
    svc = service(tmp_path, src)
    svc.run()
    svc.download(["1"], {})
    item = svc.status(show_downloaded=True).items[0]
    assert src.browser == ["1"] and item.status == "done"
    assert Path(item.path).read_bytes() == b"browser-1"


def test_when_both_downloaders_fail_the_card_says_why_without_yt_dlp(tmp_path, monkeypatch):
    src = Refused({"现场": [meta(1)]}, browser_fails=True)
    svc = service(tmp_path, src)
    svc.run()
    svc.download(["1"], {})
    item = svc.status(show_downloaded=True).items[0]
    assert item.status == "error" and "yt-dlp" not in item.error
    assert "Douyin từ chối" in item.error and "Không có luồng video sạch" in item.error
