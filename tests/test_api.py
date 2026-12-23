import platform
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.db import Database
from backend.models import AppSettings, DouyinVideoMeta, Segment
from backend.providers.douyin.base import ChannelFeedPage, DouyinAuthError


def test_channels_settings_and_paid_key_validation(tmp_path: Path):
    client = TestClient(create_app(root_dir=tmp_path))

    r = client.post(
        "/api/channels",
        json={
            "name": "Creator A",
            "profile_url": "https://www.douyin.com/user/MS4wLjABAAAA_demo",
            "min_likes": 50000,
            "max_duration_sec": 180,
        },
    )
    assert r.status_code == 200
    created = r.json()
    assert created["name"] == "Creator A"
    assert len(client.get("/api/channels").json()) == 1

    # Saving paid translator without key should return 400
    bad = client.put(
        "/api/settings",
        json={"translation_provider": "gemini", "gemini_api_key": ""},
    )
    assert bad.status_code == 400
    assert "Gemini" in bad.json()["detail"]

    # Free mode settings succeed
    ok = client.put(
        "/api/settings",
        json={"translation_provider": "local", "output_resolution": "2160p"},
    )
    assert ok.status_code == 200
    assert client.get("/api/settings").json()["output_resolution"] == "2160p"

    # Delete channel
    deleted = client.delete(f"/api/channels/{created['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/channels").json() == []


def test_scan_load_more_and_douyin_auth_error(tmp_path: Path, monkeypatch):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)

    channel = client.post(
        "/api/channels",
        json={
            "name": "Creator B",
            "profile_url": "https://www.douyin.com/user/MS4wLjABAAAA_b",
            "min_likes": 10000,
            "max_duration_sec": 180,
        },
    ).json()

    cursors_seen: list[str | None] = []

    class FakeDouyinProvider:
        def fetch_channel_videos(
            self,
            profile_url: str,
            min_likes: int,
            max_duration_sec: int = 180,
            limit: int = 30,
            cursor: str | None = None,
        ) -> ChannelFeedPage:
            cursors_seen.append(cursor)
            if cursor is None:
                return ChannelFeedPage(
                    videos=[
                        DouyinVideoMeta(
                            douyin_id="1001",
                            title="First Clip",
                            like_count=80000,
                            duration_sec=25.0,
                        )
                    ],
                    next_cursor="cursor_page_2",
                    has_more=True,
                )
            return ChannelFeedPage(
                videos=[
                    DouyinVideoMeta(
                        douyin_id="1002",
                        title="Second Clip",
                        like_count=90000,
                        duration_sec=30.0,
                    )
                ],
                next_cursor="cursor_page_3",
                has_more=False,
            )

    monkeypatch.setattr("backend.api.app.get_douyin_provider", lambda _s: FakeDouyinProvider())

    first = client.post(f"/api/channels/{channel['id']}/scan")
    assert first.status_code == 200
    assert first.json()["found"] == 1
    assert first.json()["next_cursor"] == "cursor_page_2"
    assert cursors_seen == [None]

    second = client.post(
        f"/api/channels/{channel['id']}/scan",
        json={"load_more": True},
    )
    assert second.status_code == 200
    assert second.json()["found"] == 1
    assert second.json()["next_cursor"] is None
    assert client.get("/api/channels").json()[0]["next_cursor"] is None
    assert cursors_seen == [None, "cursor_page_2"]

    # DouyinAuthError must return HTTP 401 with actionable Vietnamese message
    class ExpiredProvider:
        def fetch_channel_videos(self, *args, **kwargs):
            raise DouyinAuthError("Captcha page returned")

        def test_connection(self) -> bool:
            raise DouyinAuthError("Cookie expired")

    monkeypatch.setattr("backend.api.app.get_douyin_provider", lambda _s: ExpiredProvider())

    auth_fail = client.post(f"/api/channels/{channel['id']}/scan")
    assert auth_fail.status_code == 401
    detail = auth_fail.json()["detail"]
    assert "Cookie" in detail
    assert "Cài đặt" in detail

    cookie_fail = client.post("/api/douyin/test-cookie", json={"douyin_cookie": "bad=1"})
    assert cookie_fail.status_code == 401
    assert "Cài đặt" in cookie_fail.json()["detail"]


def test_video_detail_segments_overflow_blur_box_and_media(tmp_path: Path, monkeypatch):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)

    class SingleVideoProvider:
        def fetch_single_video(self, video_url: str) -> DouyinVideoMeta:
            return DouyinVideoMeta(
                douyin_id="777888",
                title="Test Short",
                like_count=120000,
                duration_sec=10.0,
                video_url=video_url,
            )

    monkeypatch.setattr("backend.api.app.get_douyin_provider", lambda _s: SingleVideoProvider())

    res = client.post(
        "/api/videos/from-url",
        json={"url": "https://www.douyin.com/video/777888"},
    )
    assert res.status_code == 200
    video_id = res.json()["id"]

    # Put a dummy raw file so media route and URL can be verified
    raw_file = tmp_path / "data" / "raw" / "777888.mp4"
    raw_file.write_bytes(b"fake-mp4-bytes")
    app.state.db.update_video_status(video_id, "review_ready", raw_path=str(raw_file))

    # Update segments: subtitle-only mode never flags dubbing overflow
    seg_res = client.put(
        f"/api/videos/{video_id}/segments",
        json={
            "segments": [
                {
                    "index": 0,
                    "start_sec": 0.0,
                    "end_sec": 1.0,
                    "zh_text": "你好",
                    "th_text": "นี่คือประโยคภาษาไทยที่ยาวมากเกินกว่าจะพูดทันภายในหนึ่งวินาทีแน่นอนครับ",
                },
                {
                    "index": 1,
                    "start_sec": 1.15,
                    "end_sec": 4.0,
                    "zh_text": "好的",
                    "th_text": "สวัสดี",
                },
            ]
        },
    )
    assert seg_res.status_code == 200
    segs = seg_res.json()["segments"]
    assert segs[0]["estimated_overflow"] is False
    assert segs[1]["estimated_overflow"] is False

    # Update blur box
    blur_res = client.put(
        f"/api/videos/{video_id}/blur-box",
        json={"enabled": False},
    )
    assert blur_res.status_code == 200
    assert blur_res.json()["blur_box"] == {"enabled": False}

    # GET /api/videos/{id} returns video metadata + segments + media URLs in one call
    detail = client.get(f"/api/videos/{video_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["segments"]) == 2
    assert body["segments"][0]["estimated_overflow"] is False
    assert body["blur_box"] == {"enabled": False}
    assert body["raw_media_url"] == "/media/raw/777888.mp4"

    # Media static mount serves the file
    media = client.get("/media/raw/777888.mp4")
    assert media.status_code == 200
    assert media.content == b"fake-mp4-bytes"


def test_prepare_and_render_queueing_and_validation(tmp_path: Path, monkeypatch):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)

    video_id = app.state.db.upsert_video(
        DouyinVideoMeta(
            douyin_id="999000",
            title="Queue Test",
            like_count=60000,
            duration_sec=15.0,
        )
    )

    calls: list[tuple] = []

    def fake_prepare(vid: int, jid: str) -> None:
        calls.append(("prepare", vid, jid))
        app.state.db.update_job(jid, "completed", 100, "Done")

    def fake_render(vid: int, jid: str) -> None:
        calls.append(("render", vid, jid))
        app.state.db.update_job(jid, "completed", 100, "Done")

    monkeypatch.setattr(app.state.orchestrator, "prepare_video", fake_prepare)
    monkeypatch.setattr(app.state.orchestrator, "render_video", fake_render)

    # Queue prepare in Free Mode
    prep = client.post(f"/api/videos/{video_id}/prepare")
    assert prep.status_code == 200
    prep_job_id = prep.json()["job_id"]
    assert client.get(f"/api/jobs/{prep_job_id}").json()["status"] == "completed"
    assert calls[0] == ("prepare", video_id, prep_job_id)

    # Transcribe again with another model
    assert client.post(f"/api/videos/{video_id}/prepare", json={"whisper_model": "nope"}).status_code == 422
    assert client.post(f"/api/videos/{video_id}/prepare", json={"whisper_model": "large-v3"}).status_code == 200
    assert client.get("/api/settings").json()["whisper_model"] == "large-v3"
    calls.pop()

    # Render needs the downloaded source, and refusing leaves the video's status alone
    assert client.post(f"/api/videos/{video_id}/render").status_code == 400
    assert app.state.db.get_video(video_id).status == "new"
    raw = tmp_path / "raw.mp4"
    raw.write_bytes(b"raw")
    app.state.db.update_video_status(video_id, "review_ready", raw_path=str(raw))

    # Queue render with options
    rend = client.post(
        f"/api/videos/{video_id}/render",
        json={"output_resolution": "2160p"},
    )
    assert rend.status_code == 200
    rend_job_id = rend.json()["job_id"]
    assert client.get(f"/api/jobs/{rend_job_id}").json()["status"] == "completed"
    assert calls[1] == ("render", video_id, rend_job_id)
    saved_settings = client.get("/api/settings").json()
    assert saved_settings["output_resolution"] == "2160p"

    # Migrated profiles must never send user media to a legacy provider without API key.
    app.state.db.save_settings(AppSettings(translation_provider="gemini", asr_provider="openai"))
    migrated = client.get("/api/settings").json()
    assert migrated["translation_provider"] == ("local" if platform.system() == "Darwin" else "google_free")
    assert migrated["asr_provider"] == "faster_whisper"


def test_cors_allows_vite_dev_server(tmp_path: Path):
    client = TestClient(create_app(root_dir=tmp_path))
    resp = client.options(
        "/api/channels",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_lifespan_open_output_folder_and_spa_fallback(tmp_path: Path, monkeypatch):
    dist_dir = tmp_path / "frontend" / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")

    app = create_app(root_dir=tmp_path)
    popen_calls: list[list[str]] = []
    monkeypatch.setattr(
        "backend.api.app.subprocess.Popen", lambda cmd: popen_calls.append(cmd)
    )

    with TestClient(app) as client:
        # SPA fallback serves index.html for client routes, 404 for unknown /api routes
        spa_resp = client.get("/editor/1")
        assert "SPA" in spa_resp.text
        assert spa_resp.headers.get("cache-control") == "no-store"
        assert client.get("/api/does-not-exist").status_code == 404

        video_id = app.state.db.upsert_video(
            DouyinVideoMeta(
                douyin_id="555",
                title="Output Test",
                like_count=50000,
                duration_sec=12.0,
            )
        )
        out_file = tmp_path / "data" / "outputs" / "555_thai.mp4"
        out_file.write_bytes(b"mp4")
        app.state.db.update_video_status(video_id, "exported", output_path=str(out_file))

        res = client.post(f"/api/videos/{video_id}/open-output-folder")
        assert res.status_code == 200
        assert popen_calls in ([["open", "-R", str(out_file)]], [["explorer", "/select,", str(out_file)]])



def test_series_approval_and_automation_are_opt_in(tmp_path):
    from backend.series import LOCAL
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    studio = app.state.studio
    studio.store.register(dict(mix_id="42", author_id="id", title="food", author="chef", total=2))
    status = client.get("/api/series").json()
    assert status["enabled"] is False and "channel" not in status
    assert client.post("/api/series/99/approval", json={"approved": True}).status_code == 404
    assert client.post("/api/series/42/approval", json={"approved": True}).is_success
    assert studio.store.approved(LOCAL, "42")
    assert client.post("/api/series/42/approval", json={"approved": False}).is_success
    assert not studio.store.approved(LOCAL, "42")
    assert client.post("/api/series/run", json={"enabled": True}).json()["enabled"] is True
    assert client.post("/api/series/connect", json={}).status_code in (404, 405)


def test_update_thai_title_and_unicode_media_url(tmp_path):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    vid = app.state.db.upsert_video(DouyinVideoMeta(douyin_id="7", title="菜", like_count=1, duration_sec=1))
    assert client.put(f"/api/videos/{vid}/title", json={"th_title": " ไข่ #1? "}).json() == {"th_title": "ไข่ #1?"}
    assert client.put(f"/api/videos/{vid}/title", json={"th_title": "ก" * 101}).status_code == 422
    assert client.put("/api/videos/99/title", json={"th_title": "x"}).status_code == 404
    out = app.state.paths.outputs_dir / "ไข่ #1.mp4"  # "?" is not allowed in Windows file names
    out.write_bytes(b"mp4")
    app.state.db.update_video_status(vid, "exported", output_path=str(out))
    detail = client.get(f"/api/videos/{vid}").json()
    assert detail["th_title"] == "ไข่ #1?"
    assert client.get(detail["output_media_url"]).content == b"mp4"


def test_gemini_translator_setting_persists_when_key_is_present(tmp_path: Path):
    from backend.providers.ai import get_translation_provider
    from backend.providers.ai.translate import GeminiTranslator

    app = create_app(root_dir=tmp_path)
    client = TestClient(app)

    resp = client.put(
        "/api/settings",
        json={"translation_provider": "gemini", "gemini_api_key": "AIza-test-key"},
    )
    assert resp.status_code == 200

    saved = client.get("/api/settings").json()
    assert saved["translation_provider"] == "gemini"
    assert saved["gemini_api_key"] == "AIza-test-key"
    assert isinstance(get_translation_provider(app.state.db.get_settings()), GeminiTranslator)


def test_download_preview_populates_media_urls_without_changing_status(tmp_path: Path, monkeypatch):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    video_id = app.state.db.upsert_video(
        DouyinVideoMeta(
            douyin_id="7001",
            title="Preview clip",
            like_count=1000,
            duration_sec=20.0,
            video_url="https://example.com/v.mp4",
        ),
        channel_id=None,
    )

    class FakeProvider:
        def download_video(self, meta, dest_path):
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(b"fake-mp4")
            return dest_path

    def fake_extract(video_path, output_jpg, at_sec=1.0):
        output_jpg.parent.mkdir(parents=True, exist_ok=True)
        output_jpg.write_bytes(b"jpg")
        return 1920, 1080

    monkeypatch.setattr("backend.api.app.get_douyin_provider", lambda _s: FakeProvider())
    monkeypatch.setattr("backend.api.app.extract_preview_frame", fake_extract)
    # 1. Fast remote-frame path skips full MP4 download and returns preview_frame_url immediately
    def fake_remote(video_url, output_jpg, at_sec=5.0, user_agent=None):
        output_jpg.parent.mkdir(parents=True, exist_ok=True)
        output_jpg.write_bytes(b"remote-jpg")
        return 1920, 1080

    monkeypatch.setattr("backend.api.app.extract_remote_preview_frame", fake_remote)
    fast = client.post(f"/api/videos/{video_id}/download-preview")
    assert fast.status_code == 200
    fast_body = fast.json()
    assert fast_body["status"] == "new"
    assert fast_body["preview_frame_url"].startswith("/media/work/")
    assert fast_body["raw_media_url"] is None

    # 2. Fallback to full download when remote frame extraction fails
    def fail_remote(*_a, **_kw):
        raise RuntimeError("range blocked")

    monkeypatch.setattr("backend.api.app.extract_remote_preview_frame", fail_remote)
    resp = client.post(f"/api/videos/{video_id}/download-preview")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "new"
    assert body["raw_media_url"].startswith("/media/raw/")
    assert body["preview_frame_url"].startswith("/media/work/")


def test_prepare_and_render_reject_duplicate_active_jobs_with_409(tmp_path: Path):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    video_id = app.state.db.upsert_video(
        DouyinVideoMeta(douyin_id="8080", title="Busy", like_count=100, duration_sec=10.0),
        channel_id=None,
    )
    app.state.db.update_video_status(video_id, "preparing")
    assert client.post(f"/api/videos/{video_id}/prepare").status_code == 409
    assert client.post(f"/api/videos/{video_id}/render").status_code == 409

    app.state.db.update_video_status(video_id, "rendering")
    assert client.post(f"/api/videos/{video_id}/prepare").status_code == 409
    assert client.post(f"/api/videos/{video_id}/render").status_code == 409


def test_video_detail_includes_active_job_and_recovers_stale_jobs(tmp_path: Path):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    vid = app.state.db.upsert_video(
        DouyinVideoMeta(douyin_id="9090", title="Running", like_count=500, duration_sec=60.0),
        channel_id=None,
    )
    app.state.db.update_video_status(vid, "preparing")
    job_id = app.state.db.create_job(vid, "prepare")
    app.state.db.update_job(job_id, "running", 22, "Đang tải video: 65% (20.0/30.0 MB · 5.0 MB/s)")

    detail = client.get(f"/api/videos/{vid}").json()
    assert detail["active_job"] is not None
    assert detail["active_job"]["id"] == job_id
    assert detail["active_job"]["progress"] == 22
    assert "65%" in detail["active_job"]["step"]

    # Startup recovery resets orphaned running jobs and preparing videos
    recovered = app.state.db.recover_stale_jobs()
    assert recovered >= 2
    assert app.state.db.get_video(vid).status == "new"
    assert app.state.db.get_job(job_id).status == "failed"
    assert client.get(f"/api/videos/{vid}").json()["active_job"] is None


def test_retranslate_endpoint_validates_and_queues(tmp_path: Path, monkeypatch):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    db = app.state.db
    vid = db.upsert_video(DouyinVideoMeta(douyin_id="777", title="T", like_count=1, duration_sec=5.0))
    url = f"/api/videos/{vid}/retranslate"
    calls = []
    monkeypatch.setattr(app.state.orchestrator, "retranslate_video", lambda v, j: calls.append((v, j)))

    assert client.post(url, json={"translation_provider": "google_free"}).status_code == 400
    db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=1, zh_text="你好")])
    assert client.post(url, json={"translation_provider": "gemini"}).status_code == 400  # No API key
    response = client.post(url, json={"translation_provider": "google_free"})
    assert calls == [(vid, response.json()["job_id"])]
    assert db.get_settings().translation_provider == "google_free"
    db.update_video_status(vid, "rendering")
    assert client.post(url, json={"translation_provider": "local"}).status_code == 409


def test_deleted_video_stays_gone_until_added_by_link(tmp_path: Path, monkeypatch):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    db = Database(tmp_path / "data" / "app.db")
    meta = DouyinVideoMeta(douyin_id="77", title="Clip", like_count=1, duration_sec=5.0)
    video_id = db.upsert_video(meta)
    raw = tmp_path / "data" / "raw" / "77.mp4"
    exported = tmp_path / "data" / "outputs" / "77_thai.mp4"
    work = tmp_path / "data" / "work" / str(video_id)
    work.mkdir()
    for file in (raw, exported, work / "frame.jpg"):
        file.write_bytes(b"x")
    db.update_video_status(video_id, "exported", raw_path=str(raw), output_path=str(exported))
    db.replace_segments(video_id, [Segment(index=0, start_sec=0, end_sec=1, zh_text="你好")])

    job = db.create_job(video_id, "render")
    assert client.delete(f"/api/videos/{video_id}").status_code == 409
    assert raw.exists()
    db.update_job(job, "completed", 100, "")

    assert client.delete(f"/api/videos/{video_id}").status_code == 200
    assert not raw.exists() and not work.exists() and exported.exists()
    assert client.delete(f"/api/videos/{video_id}").status_code == 404

    rescanned = db.upsert_video(meta)
    assert client.get("/api/videos").json() == []
    assert client.get(f"/api/videos/{rescanned}").status_code == 404

    class FakeProvider:
        def fetch_single_video(self, url: str) -> DouyinVideoMeta:
            return meta

    monkeypatch.setattr("backend.api.app.get_douyin_provider", lambda settings: FakeProvider())
    added = client.post("/api/videos/from-url", json={"url": "https://v.douyin.com/x"}).json()
    assert added["status"] == "new" and added["segments"] == []
    assert [v["douyin_id"] for v in client.get("/api/videos").json()] == ["77"]


def test_delete_never_touches_a_source_outside_the_raw_folder(tmp_path: Path):
    client = TestClient(create_app(root_dir=tmp_path))
    db = Database(tmp_path / "data" / "app.db")
    video_id = db.upsert_video(DouyinVideoMeta(douyin_id="78", title="Clip", like_count=1, duration_sec=5.0))
    outside = tmp_path / "mine.mp4"
    outside.write_bytes(b"x")
    db.update_video_status(video_id, "new", raw_path=str(outside))
    assert client.delete(f"/api/videos/{video_id}").status_code == 200
    assert outside.exists()


def test_vision_judge_check_reports_missing_model(tmp_path, monkeypatch):
    from backend.pipeline.vision_judge import VisionJudge

    def missing(self):
        self.message = "Bỏ qua AI: chưa có mô hình qwen2.5vl:7b."
        return False

    monkeypatch.setattr(VisionJudge, "available", missing)
    client = TestClient(create_app(root_dir=tmp_path))
    body = client.get("/api/vision-judge/check").json()
    assert body == {"ok": False, "message": "Bỏ qua AI: chưa có mô hình qwen2.5vl:7b.",
                    "pull_command": "ollama pull qwen2.5vl:7b"}


def test_exports_go_to_the_chosen_folder_and_still_play(tmp_path):
    from backend.config import export_dir

    app = create_app(root_dir=tmp_path / "app")
    client = TestClient(app)
    paths = app.state.paths
    folder = client.get("/api/output-folder").json()
    assert folder == {"path": str(paths.outputs_dir), "default": str(paths.outputs_dir), "custom": False}

    chosen = tmp_path / "Video xuất" / "Thái"
    assert client.put("/api/settings", json={"output_dir": str(chosen)}).status_code == 200
    assert chosen.is_dir()
    assert export_dir(paths, app.state.db.get_settings()) == chosen
    assert client.get("/api/output-folder").json()["custom"] is True
    assert client.put("/api/settings", json={"output_dir": "relative/folder"}).status_code == 422

    vid = app.state.db.upsert_video(DouyinVideoMeta(douyin_id="8", title="菜", like_count=1, duration_sec=1))
    out = chosen / "ไข่.mp4"
    out.write_bytes(b"mp4")
    app.state.db.update_video_status(vid, "exported", output_path=str(out))
    url = client.get(f"/api/videos/{vid}").json()["output_media_url"]
    assert client.get(url).content == b"mp4"

    assert client.put("/api/settings", json={"output_dir": ""}).status_code == 200
    assert export_dir(paths, app.state.db.get_settings()) == paths.outputs_dir


def test_a_page_that_rebinds_its_domain_to_this_computer_is_refused(tmp_path: Path):
    """DNS rebinding: a web page whose name now points at 127.0.0.1 must not read the keys and cookie."""
    client = TestClient(create_app(root_dir=tmp_path))
    assert client.get("/api/settings", headers={"host": "evil.example:51234"}).status_code == 400
    for host in ("127.0.0.1:51234", "localhost:5173"):
        assert client.get("/api/settings", headers={"host": host}).status_code == 200


def test_a_video_with_a_job_still_waiting_to_start_takes_no_second_one(tmp_path: Path):
    """Its status changes only once the job runs: a second click before that must not start another."""
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    db = app.state.db
    vid = db.upsert_video(DouyinVideoMeta(douyin_id="8", title="菜", like_count=1, duration_sec=1))
    raw = tmp_path / "8.mp4"
    raw.write_bytes(b"x")
    db.update_video_status(vid, "review_ready", raw_path=str(raw))
    db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=1, zh_text="好", th_text="ดี")])
    db.create_job(vid, "prepare")  # accepted, not started yet
    for path, body in ((f"/api/videos/{vid}/prepare", None), (f"/api/videos/{vid}/render", None),
                       (f"/api/videos/{vid}/screen-scan", None),
                       (f"/api/videos/{vid}/retranslate", {"translation_provider": "google_free"})):
        assert client.post(path, json=body).status_code == 409, path
