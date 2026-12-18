from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.music import music_routes
from backend.music_service import MusicFilter, MusicItem, MusicStatus


def item(**kw):
    base = dict(douyin_id="1", name="周深 - 大鱼", title="t", author="a", cover_url="", likes=1, duration_sec=60,
                width=1920, height=1080, create_time=0, ai=False, landscape=True, status="new")
    return MusicItem(**{**base, **kw})


class Fake:
    folder = "/x/Nhạc Trung"

    def __init__(self):
        self.calls = []
        self.flt = MusicFilter()
        self.scanning = False
        self.opened = []

    def status(self, show_downloaded=False, ai="all"):
        self.calls.append(("status", show_downloaded, ai))
        return MusicStatus(filter=self.flt, scanning=self.scanning, downloading=False, message="", 
                           needs_verification=False, items=[item()], folder=self.folder)

    def filter(self):
        return self.flt

    def save(self, flt):
        self.flt = flt

    def run(self, interactive=False):
        self.calls.append(("run", interactive))

    def download(self, ids, names):
        self.calls.append(("download", ids, names))

    def rename(self, douyin_id, name):
        if douyin_id != "1":
            raise KeyError(douyin_id)
        return item(name=name)


def client(fake):
    app = FastAPI()
    app.include_router(music_routes(fake, open_folder=fake.opened.append))
    return TestClient(app)


def test_status_passes_filters():
    fake = Fake()
    r = client(fake).get("/api/music", params={"show_downloaded": "true", "ai": "only"})
    assert r.status_code == 200 and r.json()["items"][0]["name"] == "周深 - 大鱼"
    assert fake.calls[-1] == ("status", True, "only")


def test_save_filter():
    fake = Fake()
    r = client(fake).put("/api/music", json={"keywords": ["现场"], "days": 30, "min_likes": 5,
                                             "min_duration_sec": 60, "max_duration_sec": 900})
    assert r.status_code == 200 and fake.flt.days == 30 and r.json()["filter"]["keywords"] == ["现场"]


def test_run_starts_and_refuses_twice_or_without_keywords():
    fake = Fake()
    c = client(fake)
    assert c.post("/api/music/run", json={"interactive": True}).json() == {"started": True}
    assert ("run", True) in fake.calls
    fake.scanning = True
    r = c.post("/api/music/run", json={})
    assert r.status_code == 409 and r.json()["detail"] == "Đang tìm, vui lòng chờ."
    fake.scanning, fake.flt = False, MusicFilter(keywords=[])
    r = c.post("/api/music/run", json={})
    assert r.status_code == 400 and r.json()["detail"] == "Thêm ít nhất một từ khoá."


def test_download_rename_and_open_folder(tmp_path):
    fake = Fake()
    fake.folder = str(tmp_path / "Nhạc Trung")
    c = client(fake)
    assert c.post("/api/music/download", json={"ids": ["1"], "names": {"1": "新名"}}).json() == {"started": True}
    assert ("download", ["1"], {"1": "新名"}) in fake.calls
    assert c.patch("/api/music/1", json={"name": "新名"}).json()["name"] == "新名"
    assert c.patch("/api/music/9", json={"name": "x"}).status_code == 404
    assert c.post("/api/music/open-folder").json() == {"path": fake.folder}
    assert [str(p) for p in fake.opened] == [fake.folder]
