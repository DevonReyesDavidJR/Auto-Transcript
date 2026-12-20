from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.series import routes
from test_film_series import Source, mix, setup, use


def client(tmp_path):
    _, _, th, en = setup(tmp_path)
    app = FastAPI()
    app.include_router(routes(th))
    app.include_router(routes(en, prefix="/api/films/series"))
    return TestClient(app), th, en


def test_each_line_lists_its_own_collections(tmp_path):
    c, th, en = client(tmp_path)
    use(th, Source([mix(1)]))
    use(en, Source([mix(2)]))
    assert c.post("/api/series/discover", json={"seed": "1"}).status_code == 200
    assert c.post("/api/films/series/discover", json={"seed": "2"}).status_code == 200
    assert [m["mix_id"] for m in c.get("/api/series").json()["mixes"]] == ["1"]
    assert [m["mix_id"] for m in c.get("/api/films/series").json()["mixes"]] == ["2"]
    assert c.get("/api/films/series/1/episodes").status_code == 404


def test_per_day_and_rename(tmp_path):
    c, th, en = client(tmp_path)
    use(en, Source([mix(2)]))
    c.post("/api/films/series/discover", json={"seed": "2"})
    assert c.put("/api/films/series/per-day", json={"per_day": 3}).json()["per_day"] == 3
    assert c.get("/api/series").json()["per_day"] == 10
    assert c.put("/api/films/series/per-day", json={"per_day": 0}).status_code == 422
    r = c.patch("/api/films/series/2", json={"title": "  My Film "})
    assert r.status_code == 200 and r.json()["mixes"][0]["display_title"] == "My Film"
    assert c.patch("/api/films/series/2", json={"title": " "}).status_code == 400
    assert c.patch("/api/films/series/9", json={"title": "x"}).status_code == 404


def test_run_switch_is_per_line(tmp_path):
    c, th, en = client(tmp_path)
    assert c.post("/api/films/series/run", json={"enabled": True}).json()["enabled"] is True
    assert c.get("/api/series").json()["enabled"] is False
    assert en.get("enabled") == "1" and th.get("enabled") == ""


def test_discover_from_a_pasted_episode_link(tmp_path):
    c, th, en = client(tmp_path)
    seen = []

    class Seeds(Source):
        def discover(self, seed, **kw):
            seen.append((seed, kw))  # the English line searches films, not food
            return self.mixes

    use(en, Seeds([mix(2)]))
    en.resolve = lambda link: "777"  # a short v.douyin.com link is resolved through Douyin
    text = "7.1 复制打开抖音 https://www.douyin.com/video/7412345 霸道总裁"
    assert c.post("/api/films/series/discover", json={"link": text}).status_code == 200
    assert c.post("/api/films/series/discover", json={"link": "https://v.douyin.com/abc/"}).status_code == 200
    assert seen == [("7412345", {"film": True}), ("777", {"film": True})]
    assert c.post("/api/films/series/discover", json={"link": "không có link"}).status_code == 200
    assert "Không thấy link Douyin" in c.get("/api/films/series").json()["scan_message"]


def test_a_jingxuan_modal_link_is_read_without_asking_douyin(tmp_path):
    c, th, en = client(tmp_path)
    seen = []

    class Seeds(Source):
        def discover(self, seed, **kw):
            seen.append(seed)
            return self.mixes

    use(en, Seeds([mix(2)]))
    en.resolve = lambda link: (_ for _ in ()).throw(AssertionError("asked Douyin"))
    c.post("/api/films/series/discover", json={"link": "https://www.douyin.com/jingxuan?modal_id=7710227303875366186"})
    assert seen == ["7710227303875366186"]
