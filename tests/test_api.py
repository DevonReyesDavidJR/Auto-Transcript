from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.models import AppSettings, DouyinVideoMeta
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

    # Saving paid TTS without key should return 400
    bad = client.put(
        "/api/settings",
        json={"tts_provider": "elevenlabs", "elevenlabs_api_key": ""},
    )
    assert bad.status_code == 400
    assert "ElevenLabs" in bad.json()["detail"]

    # Free mode settings succeed
    ok = client.put(
        "/api/settings",
        json={"tts_provider": "edge_tts", "ducking_db": -13.0},
    )
    assert ok.status_code == 200
    assert client.get("/api/settings").json()["ducking_db"] == -13.0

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

    # Update segments: segment 0 is super long for a 1.0s slot -> estimated_overflow=True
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
    assert segs[0]["estimated_overflow"] is True
    assert segs[0]["max_recommended_chars"] > 0
    assert segs[1]["estimated_overflow"] is False

    # Update blur box
    blur_res = client.put(
        f"/api/videos/{video_id}/blur-box",
        json={"enabled": True, "x_pct": 0.1, "y_pct": 0.65, "w_pct": 0.8, "h_pct": 0.2},
    )
    assert blur_res.status_code == 200
    assert blur_res.json()["blur_box"]["y_pct"] == 0.65

    # GET /api/videos/{id} returns video metadata + segments + media URLs in one call
    detail = client.get(f"/api/videos/{video_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["segments"]) == 2
    assert body["segments"][0]["estimated_overflow"] is True
    assert body["blur_box"]["y_pct"] == 0.65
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

    def fake_render(vid: int, jid: str, allow_overflow: bool = False) -> None:
        calls.append(("render", vid, jid, allow_overflow))
        app.state.db.update_job(jid, "completed", 100, "Done")

    monkeypatch.setattr(app.state.orchestrator, "prepare_video", fake_prepare)
    monkeypatch.setattr(app.state.orchestrator, "render_video", fake_render)

    # Queue prepare in Free Mode
    prep = client.post(f"/api/videos/{video_id}/prepare")
    assert prep.status_code == 200
    prep_job_id = prep.json()["job_id"]
    assert client.get(f"/api/jobs/{prep_job_id}").json()["status"] == "completed"
    assert calls[0] == ("prepare", video_id, prep_job_id)

    # Queue render with options
    rend = client.post(
        f"/api/videos/{video_id}/render",
        json={
            "allow_overflow": True,
            "tts_voice": "th-TH-NiwatNeural",
            "ducking_db": -14.0,
        },
    )
    assert rend.status_code == 200
    rend_job_id = rend.json()["job_id"]
    assert client.get(f"/api/jobs/{rend_job_id}").json()["status"] == "completed"
    assert calls[1] == ("render", video_id, rend_job_id, True)
    saved_settings = client.get("/api/settings").json()
    assert saved_settings["tts_voice"] == "th-TH-NiwatNeural"
    assert saved_settings["tts_provider"] == "edge_tts"
    assert saved_settings["ducking_db"] == -14.0

    # Migrated profiles must never send user media to a legacy provider.
    app.state.db.save_settings(AppSettings(tts_provider="elevenlabs", translation_provider="gemini",
                                           asr_provider="openai"))
    migrated = client.get("/api/settings").json()
    assert migrated["translation_provider"] == migrated["tts_provider"] == "local"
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
        assert popen_calls == [["open", "-R", str(out_file)]]



def test_series_approval_is_scoped_and_automation_opt_in(tmp_path):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    studio = app.state.studio
    studio.store.register(dict(mix_id="42", author_id="id", title="food", author="chef", total=2))
    assert client.get("/api/series").json()["enabled"] is False
    assert client.post("/api/series/42/approval", json={"approved": True}).status_code == 409
    studio.store.set(channel="c", channel_title="test")
    assert client.post("/api/series/42/approval", json={"approved": True, "channel":"c"}).is_success
    assert studio.store.approved("c", "42")
    assert not studio.store.approved("other", "42")
    assert client.post("/api/series/42/approval", json={"approved": False, "channel":"c"}).is_success
    assert not studio.store.approved("c", "42")


def test_update_thai_title_and_unicode_media_url(tmp_path):
    app = create_app(root_dir=tmp_path)
    client = TestClient(app)
    vid = app.state.db.upsert_video(DouyinVideoMeta(douyin_id="7", title="菜", like_count=1, duration_sec=1))
    assert client.put(f"/api/videos/{vid}/title", json={"th_title": " ไข่ #1? "}).json() == {"th_title": "ไข่ #1?"}
    assert client.put(f"/api/videos/{vid}/title", json={"th_title": "ก" * 101}).status_code == 422
    assert client.put("/api/videos/99/title", json={"th_title": "x"}).status_code == 404
    out = app.state.paths.outputs_dir / "ไข่ #1?.mp4"
    out.write_bytes(b"mp4")
    app.state.db.update_video_status(vid, "exported", output_path=str(out))
    detail = client.get(f"/api/videos/{vid}").json()
    assert detail["th_title"] == "ไข่ #1?"
    assert client.get(detail["output_media_url"]).content == b"mp4"


def test_voice_choice_is_saved_and_previewed(tmp_path, monkeypatch):
    from backend.providers.ai import EdgeTTSProvider, KanyaTTS

    spoken = []

    def speak(self, text, out, voice=None):
        spoken.append((type(self), text, self.default_voice))
        out.write_bytes(b"mp3")
        return out

    monkeypatch.setattr(KanyaTTS, "synthesize", speak)
    monkeypatch.setattr(EdgeTTSProvider, "synthesize", speak)
    app = create_app(root_dir=tmp_path)
    monkeypatch.setattr(app.state.orchestrator, "render_video", lambda *args: None)
    client = TestClient(app)
    vid = app.state.db.upsert_video(DouyinVideoMeta(douyin_id="7", title="菜", like_count=1, duration_sec=1))
    assert client.post(f"/api/videos/{vid}/render", json={"tts_voice": "Kanya trầm"}).is_success
    assert app.state.db.get_settings().tts_voice == "Kanya trầm"
    res = client.get("/api/tts/preview", params={"text": "ไข่", "voice": "Kanya cao"})
    assert res.content == b"mp3" and res.headers["content-type"] == "audio/mpeg"
    edge = "th-TH-PremwadeeNeural"
    assert client.get("/api/tts/preview", params={"text": "ไข่", "voice": edge}).is_success
    assert spoken == [(KanyaTTS, "ไข่", "Kanya cao"), (EdgeTTSProvider, "ไข่", edge)]
    assert client.get("/api/tts/preview", params={"text": "ไข่", "voice": "x"}).status_code == 422
    assert client.get("/api/tts/preview", params={"text": " ", "voice": "Kanya"}).status_code == 422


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
