from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.films import film_routes
from backend.config import AppPaths
from backend.db import Database
from backend.film_service import FilmFilter, FilmService
from backend.models import DouyinVideoMeta

NOW = 1_800_000_000
DAY = 86400


def meta(i, likes=50000, dur=300, age_days=1, w=1920, h=1080, title="AI短剧 第一集"):
    return DouyinVideoMeta(douyin_id=str(i), title=title, like_count=likes, duration_sec=dur, width=w, height=h,
                           create_time=NOW - age_days * DAY, video_url=f"https://v/{i}")


class Store:
    def __init__(self):
        self.values = {}

    def set(self, **kw):
        self.values.update(kw)

    def state(self):
        return dict(self.values)


class Source:
    def __init__(self, found):
        self.found = found

    def search_many(self, keywords, days, **kw):
        return self.found, [], ""


class Studio:
    def __init__(self, source):
        self.store, self._source = Store(), source

    def source(self, interactive=False):
        return self._source


def service(tmp_path, found):
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    return db, FilmService(db, Studio(Source(found)), now=lambda: NOW)


def test_run_filters_like_nhac_trung(tmp_path):
    db, svc = service(tmp_path, {"AI短剧": [meta(1), meta(2, age_days=40), meta(3, likes=10), meta(4, dur=20)]})
    svc.run()
    st = svc.status()
    assert [i.douyin_id for i in st.items] == ["1"]
    assert "1 quá cũ" in st.message and "1 ít like" in st.message and "1 không hợp độ dài" in st.message


def test_add_puts_english_videos_in_kho_video(tmp_path):
    db, svc = service(tmp_path, {"AI短剧": [meta(1), meta(2)]})
    svc.run()
    result = svc.add(["1"])
    assert result == {"added": ["1"], "refused": {}}
    assert db.video_lang("1") == "en"
    assert [i.douyin_id for i in svc.status().items] == ["2"]
    assert {i.douyin_id: i.added for i in svc.status(show_added=True).items} == {"1": True, "2": False}


def test_a_thai_library_video_is_refused(tmp_path):
    db, svc = service(tmp_path, {"AI短剧": [meta(1)]})
    db.upsert_video(meta(1))
    svc.run()
    assert svc.add(["1"]) == {"added": [], "refused": {"1": "Đã có trong Kho video (tiếng Thái)."}}
    assert db.video_lang("1") == "th"


def test_a_deleted_video_comes_back_when_added(tmp_path):
    db, svc = service(tmp_path, {"AI短剧": [meta(1)]})
    vid = db.upsert_video(meta(1), lang="en")
    db.delete_video(vid)
    svc.run()
    assert svc.add(["1"])["added"] == ["1"]
    assert any(v.douyin_id == "1" for v in db.list_videos())


def test_todays_filter_hides_stale_rows(tmp_path):
    db, svc = service(tmp_path, {"AI短剧": [meta(1, age_days=10)]})
    svc.run()
    assert len(svc.status().items) == 1
    svc.save(FilmFilter(days=7))
    assert svc.status().items == []


def test_routes(tmp_path):
    db, svc = service(tmp_path, {"AI短剧": [meta(1)]})
    c = TestClient(FastAPI())
    c.app.include_router(film_routes(svc))
    assert c.get("/api/films").json()["filter"]["keywords"][0] == "AI短剧"
    assert c.put("/api/films", json={**FilmFilter().model_dump(), "keywords": []}).status_code == 200
    assert c.post("/api/films/run", json={}).status_code == 400
    c.put("/api/films", json=FilmFilter().model_dump())
    assert c.post("/api/films/run", json={}).status_code == 200
    assert c.post("/api/films/add", json={"ids": ["1"]}).json()["added"] == ["1"]


class LinkProvider:
    def __init__(self, found):
        self.found = found

    def fetch_single_video(self, url):
        return self.found


def test_a_pasted_film_goes_to_kho_video_in_english(tmp_path):
    db, svc = service(tmp_path, {})
    svc.provider = lambda: LinkProvider(meta(5, likes=1))
    assert svc.add_link("https://www.douyin.com/video/5") == {"added": ["5"], "refused": {}}
    assert db.video_lang("5") == "en"


def test_a_pasted_thai_video_is_refused(tmp_path):
    db, svc = service(tmp_path, {})
    db.upsert_video(meta(5))
    svc.provider = lambda: LinkProvider(meta(5))
    assert svc.add_link("https://www.douyin.com/video/5")["refused"] == {"5": "Đã có trong Kho video (tiếng Thái)."}


def test_paste_route(tmp_path):
    db, svc = service(tmp_path, {})
    svc.provider = lambda: LinkProvider(meta(5))
    c = TestClient(FastAPI())
    c.app.include_router(film_routes(svc))
    assert c.post("/api/films/link", json={"url": "https://v.douyin.com/x/"}).json()["added"] == ["5"]
    assert c.post("/api/films/link", json={"url": "abc"}).status_code == 400


def test_added_means_in_kho_video_now(tmp_path):
    db, svc = service(tmp_path, {"AI短剧": [meta(1), meta(2), meta(3)]})
    db.upsert_video(meta(1))  # already in Kho video in Thai, from another page
    gone = db.upsert_video(meta(2), lang="en")
    db.delete_video(gone)  # deleted from Kho video: a fresh card again
    svc.run()
    assert sorted(i.douyin_id for i in svc.status().items) == ["2", "3"]
    assert {i.douyin_id: i.added for i in svc.status(show_added=True).items} == {"1": True, "2": False, "3": False}
    assert "1 đã đưa vào Kho video" in svc.status().message
