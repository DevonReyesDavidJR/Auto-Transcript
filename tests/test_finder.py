from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx

from backend.api.app import create_app
from backend.models import DouyinVideoMeta
from backend.providers.douyin import DouyinFetchError
from backend.providers.douyin.base import ChannelFeedPage, DouyinVerificationRequired
from backend.providers.douyin.discovery import Browser


def meta(i, title="猫", w=1080, h=1920, likes=90000, sec=30):
    return DouyinVideoMeta(douyin_id=str(i), title=title, like_count=likes, duration_sec=sec,
                           video_url="https://cdn.example/v.mp4", width=w, height=h)


def make(tmp_path, monkeypatch, search, channel_pages=()):
    app = create_app(root_dir=tmp_path)
    pages = iter(channel_pages)

    def fetch(*_args):
        page = next(pages)
        if isinstance(page, Exception):
            raise page
        return ChannelFeedPage(videos=page)

    monkeypatch.setattr("backend.finder.get_douyin_provider", lambda s: SimpleNamespace(fetch_channel_videos=fetch))
    monkeypatch.setattr(app.state.studio, "source", lambda interactive=False: SimpleNamespace(search=search))
    return app, TestClient(app)


def test_find_merges_sources_prefers_portrait_and_filters(tmp_path, monkeypatch):
    found = [meta(1, "无关标题", 1920, 1080, likes=999999), meta(2, "小猫"), meta(3, likes=10), meta(4, sec=600),
             meta(5, "方形猫", 1080, 1080, likes=60000)]
    app, client = make(tmp_path, monkeypatch, lambda term: found,
                       [DouyinFetchError("mất mạng"), [meta(6, "狗"), meta(7, "大猫", likes=70000)]])
    for n in ("a", "b"):
        app.state.db.upsert_channel(n, f"https://www.douyin.com/user/{n}")
    flt = client.get("/api/find").json()["filter"] | {"keywords": "猫，猫"}
    assert client.put("/api/find", json=flt).status_code == 200
    assert client.post("/api/find/run", json={}).json() == {"started": True}
    status = client.get("/api/find").json()
    # Search results count as on topic even when the title lacks the keyword. Landscape comes last.
    assert [v["douyin_id"] for v in status["videos"]] == ["2", "7", "5", "1"]
    assert "4 video mới" in status["message"] and "mất mạng" in status["message"]
    assert not status["scanning"] and status["last_run"] > 0

    only = client.put("/api/find", json=flt | {"orientation": "portrait"}).json()
    assert [v["douyin_id"] for v in only["videos"]] == ["2", "7", "5"]


def test_captcha_keeps_channel_results_and_asks_for_a_person(tmp_path, monkeypatch):
    def blocked(_term):
        raise DouyinVerificationRequired("Douyin yêu cầu xác minh")

    app, client = make(tmp_path, monkeypatch, blocked, [[meta(1)]])
    app.state.db.upsert_channel("a", "https://www.douyin.com/user/a")
    client.put("/api/find", json={"keywords": "猫"})
    client.post("/api/find/run", json={})
    status = client.get("/api/find").json()
    assert status["needs_verification"] and len(status["videos"]) == 1


def test_run_needs_a_source_and_a_topic(tmp_path, monkeypatch):
    _, client = make(tmp_path, monkeypatch, None)
    client.put("/api/find", json={"keywords": ""})
    assert client.post("/api/find/run", json={}).status_code == 400
    client.put("/api/find", json={"keywords": "猫", "channels": False, "douyin": False})
    assert client.post("/api/find/run", json={}).status_code == 400


def test_due_follows_the_interval(tmp_path, monkeypatch):
    from backend.finder import Finder, FindFilter

    app, _ = make(tmp_path, monkeypatch, None)
    finder = Finder(app.state.studio)
    assert not finder.due()
    finder.save(FindFilter(interval_hours=1))
    assert finder.due()
    finder.store.set(find_last=str(__import__("time").time()))
    assert not finder.due()


def test_browser_search_reads_the_feed_and_skips_other_items():
    item = {"aweme_id": "1", "desc": "猫", "video": {"duration": 9000, "width": 720, "height": 1280}}
    feed = {"status_code": 0, "data": [{"aweme_info": item}, {"card": 1}, {"aweme_info": {"aweme_id": "2", "images": [1]}}]}
    handlers = {}
    page = SimpleNamespace(on=handlers.__setitem__, mouse=SimpleNamespace(wheel=lambda *a: None))

    def goto(*_args, **_kwargs):
        handlers["response"](SimpleNamespace(
            url="https://www.douyin.com/aweme/v1/web/search/item/?keyword=%E7%8C%AB", status=200, json=lambda: feed))

    page.goto = goto
    browser = Browser(page, False)
    browser._verify = lambda: None
    videos = browser.search("猫")
    assert [(v.douyin_id, v.width, v.height) for v in videos] == [("1", 720, 1280)]


def test_stream_forwards_range_and_refreshes_an_expired_link(tmp_path, monkeypatch):
    app, client = make(tmp_path, monkeypatch, None)
    video_id = app.state.db.upsert_video(meta(1))
    fresh = meta(1).model_copy(update={"video_url": "https://cdn.example/new.mp4"})
    monkeypatch.setattr("backend.api.app.get_douyin_provider", lambda s: SimpleNamespace(fetch_single_video=lambda i: fresh))

    def cdn(request):
        if request.url.path != "/new.mp4":
            return httpx.Response(403)
        assert request.headers["range"] == "bytes=0-3"
        return httpx.Response(206, content=iter([b"abcd"]), headers={"content-type": "video/mp4", "content-range": "bytes 0-3/9"})

    real = httpx.Client
    monkeypatch.setattr("backend.api.app.httpx.Client", lambda **kw: real(transport=httpx.MockTransport(cdn), **kw))
    response = client.get(f"/api/videos/{video_id}/stream", headers={"Range": "bytes=0-3"})
    assert (response.status_code, response.content) == (206, b"abcd")
    assert response.headers["content-range"] == "bytes 0-3/9"


def test_notes_roundtrip_and_scan_needs_a_downloaded_video(tmp_path, monkeypatch):
    app, client = make(tmp_path, monkeypatch, None)
    video_id = app.state.db.upsert_video(meta(1))
    note = {"start_sec": 1, "end_sec": 3, "zh_text": "面馆", "th_text": "ร้านบะหมี่", "y_pct": 0.08}
    sent, note = note, {**note, "kind": "note", "color": "", "x_pct": 0.5, "w_pct": 0.0, "size": 0.0,
                        "h_pct": 0.0, "role": "", "placement": "in_place"}  # old-style gloss
    assert client.put(f"/api/videos/{video_id}/notes", json={"notes": [sent]}).json() == [note]
    app.state.db.upsert_video(meta(1))  # a rescan keeps the edits
    assert client.get(f"/api/videos/{video_id}").json()["notes"] == [note]
    assert client.post(f"/api/videos/{video_id}/screen-scan").status_code == 400


def test_frame_is_taken_two_seconds_in_cached_and_falls_back_to_the_cover(tmp_path, monkeypatch):
    app, client = make(tmp_path, monkeypatch, None)
    db = app.state.db
    video_id = db.upsert_video(meta(1))
    asked = []

    def grab(_url, out, at_sec, user_agent):
        asked.append(at_sec)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"jpg")

    monkeypatch.setattr("backend.api.app.extract_remote_preview_frame", grab)
    for _ in range(2):
        assert client.get(f"/api/videos/{video_id}/frame").content == b"jpg"
    assert asked == [2.0]

    def broken(*_args, **_kwargs):
        raise RuntimeError("expired")

    monkeypatch.setattr("backend.api.app.extract_remote_preview_frame", broken)
    other = db.upsert_video(meta(2).model_copy(update={"cover_url": "https://cdn.example/c.jpg"}))
    response = client.get(f"/api/videos/{other}/frame", follow_redirects=False)
    assert response.headers["location"] == "https://cdn.example/c.jpg"


def test_speech_subtitles_switch_is_kept_per_video(tmp_path, monkeypatch):
    app, client = make(tmp_path, monkeypatch, None)
    video_id = app.state.db.upsert_video(meta(1))
    assert client.get(f"/api/videos/{video_id}").json()["speech_subtitles"] is True
    response = client.put(f"/api/videos/{video_id}/speech-subtitles", json={"enabled": False})
    assert response.json()["speech_subtitles"] is False
    app.state.db.upsert_video(meta(1))  # a rescan keeps the choice
    assert client.get(f"/api/videos/{video_id}").json()["speech_subtitles"] is False


def test_export_frame_is_chosen_per_video(tmp_path, monkeypatch):
    app, client = make(tmp_path, monkeypatch, None)
    video_id = app.state.db.upsert_video(meta(1))
    assert client.get(f"/api/videos/{video_id}").json()["aspect"] == ""  # by language
    assert client.put(f"/api/videos/{video_id}/aspect", json={"aspect": "original"}).json()["aspect"] == "original"
    app.state.db.upsert_video(meta(1))  # a rescan keeps the choice
    assert client.get(f"/api/videos/{video_id}").json()["aspect"] == "original"
    assert client.put(f"/api/videos/{video_id}/aspect", json={"aspect": "4:3"}).status_code == 422


def test_dubbing_is_switched_on_per_video_with_a_voice(tmp_path, monkeypatch):
    app, client = make(tmp_path, monkeypatch, None)
    video_id = app.state.db.upsert_video(meta(1))
    body = client.get(f"/api/videos/{video_id}").json()
    assert body["dub"] is False and body["dub_voice"] == ""
    body = client.put(f"/api/videos/{video_id}/dub", json={"enabled": True, "voice": "th-TH-NiwatNeural"}).json()
    assert body["dub"] is True and body["dub_voice"] == "th-TH-NiwatNeural"
    voices = client.get("/api/dub/voices").json()
    assert voices["th"][0] == {"id": "th-TH-PremwadeeNeural", "name": "Premwadee (nữ)"} and voices["en"]
