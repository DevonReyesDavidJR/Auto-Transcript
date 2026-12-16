import json
from urllib.parse import parse_qs

from unittest.mock import Mock

import httpx
import pytest

from backend import youtube


class Google:
    def __init__(self):
        self.playlists = []
        self.uploads = []
        self.members = []
        self.sessions = 0
        self.privacy = "private"
        self.status = "processed"
        self.drop = ""
        self.received = b""

    def interrupt(self, step):
        if self.drop == step:
            self.drop = ""
            raise httpx.ReadTimeout("connection lost")

    def __call__(self, request):
        path = request.url.path.split("/")[-1]
        if path == "token":
            assert parse_qs(request.content.decode())["refresh_token"] == ["refresh"]
            return httpx.Response(200, json={"access_token": "fresh"})
        assert request.headers["Authorization"] == "Bearer fresh"
        if path == "channels":
            return httpx.Response(200, json={"items": [{
                "id": "c", "snippet": {"title": "Food"},
                "contentDetails": {"relatedPlaylists": {"uploads": "up"}},
            }]})
        if request.method == "GET":
            if path == "videos":
                assert "maxResults" not in request.url.params
                status = {"privacyStatus": self.privacy, "uploadStatus": self.status}
                return httpx.Response(200, json={"items": [{"id": "v", "status": status}]})
            if path == "playlists":
                return httpx.Response(200, json={"items": self.playlists})
            assert path == "playlistItems"
            items = self.uploads if request.url.params["playlistId"] == "up" else self.members
            return httpx.Response(200, json={"items": items})
        if path == "session":
            if not request.content:
                if self.uploads:
                    return httpx.Response(404)
                return httpx.Response(308, headers={"Range": "bytes=0-1"})
            if self.drop == "partial":
                self.received = request.content[:2]
                self.interrupt("partial")
            self.received += request.content
            self.uploads.append({"snippet": {"description": self.video["snippet"]["description"],
                                              "resourceId": {"videoId": "v"}}})
            self.video["status"]["privacyStatus"] = self.privacy
            self.interrupt("video")
            return httpx.Response(201, json={"id": "v", **self.video})
        body = json.loads(request.content)
        if path == "videos":
            self.video = body
            self.sessions += 1
            return httpx.Response(200, headers={"Location": "https://www.googleapis.com/session"})
        if path == "playlists":
            item = {"id": "p", **body}
            item["snippet"]["channelId"] = "c"
            self.playlists.append(item)
        else:
            assert path == "playlistItems"
            item = {"id": "m", **body}
            self.members.append(item)
        self.interrupt(path)
        return httpx.Response(200, json=item)


@pytest.fixture
def publish(tmp_path, monkeypatch):
    google = Google()
    monkeypatch.setattr(youtube, "_credentials", lambda: {
        "client_id": "client", "client_secret": "secret", "refresh_token": "refresh"})
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(google), **kw))
    path = tmp_path / "episode.mp4"
    path.write_bytes(b"movie")

    def run(allowed=lambda: True, channel="c", privacy="private"):
        return youtube.YouTube(tmp_path).publish(channel, "mix", "src", path,
                                                  "อาหาร", "ตอน", "คำ", 0, privacy, allowed)
    return run, google


@pytest.mark.parametrize("step", ["playlists", "partial", "video", "playlistItems"])
def test_restart_after_lost_response(publish, step):
    run, google = publish
    google.drop = step
    with pytest.raises(RuntimeError):
        run()
    assert run() == run() == "v"
    assert google.received == b"movie"
    assert google.sessions == len(google.playlists) == len(google.uploads) == len(google.members) == 1
    assert google.members[0]["snippet"] == {
        "position": 0, "playlistId": "p", "resourceId": {"kind": "youtube#video", "videoId": "v"}}


def test_invisible_playlist_blocks_second_insert(publish):
    run, google = publish
    google.drop = "playlists"
    with pytest.raises(RuntimeError):
        run()
    google.playlists.clear()
    with pytest.raises(RuntimeError):
        run()
    assert not google.playlists and not google.sessions


def test_channel_and_consent_checked(publish):
    run, google = publish
    with pytest.raises(RuntimeError):
        run(channel="other")
    with pytest.raises(RuntimeError):
        run(allowed=lambda: False)
    assert not google.playlists and not google.sessions


def test_connect_disconnect(tmp_path, monkeypatch):
    vault = []
    monkeypatch.setattr(youtube, "_save_credentials", vault.append)
    monkeypatch.setattr(youtube, "_authorize", lambda client_id: ("code", "url", "verifier"))
    monkeypatch.setattr(youtube, "_token", lambda *a, **k: {"access_token": "fresh", "refresh_token": "refresh"})
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(Google()), **kw))
    yt = youtube.YouTube(tmp_path)
    assert yt.connect('{"installed":{"client_id":"id","client_secret":"secret"}}') == yt.account() == {
        "id": "c", "title": "Food"}
    assert vault[-1]["refresh_token"] == "refresh"
    monkeypatch.setattr(youtube, "_credentials", lambda: vault[-1])
    yt.disconnect()
    assert vault[-1] == {"client_id": "id", "client_secret": "secret"} and yt.account() is None
    assert yt.has_client() and yt.connect()["id"] == "c"  # no file the second time


def test_cancelled_login_remembers_client_but_not_an_account(tmp_path, monkeypatch):
    vault = []
    monkeypatch.setattr(youtube, "_save_credentials", vault.append)
    monkeypatch.setattr(youtube, "_authorize", Mock(side_effect=RuntimeError("cancelled")))
    yt = youtube.YouTube(tmp_path)
    with pytest.raises(ValueError):
        yt.connect()
    with pytest.raises(RuntimeError, match="cancelled"):
        yt.connect('{"installed":{"client_id":"id","client_secret":"secret"}}')
    assert yt.has_client() and yt.account() is None
    assert vault == [{"client_id": "id", "client_secret": "secret"}]


def test_privacy_mismatch_requires_correction_without_reupload(publish):
    run, google = publish
    google.privacy = "unlisted"
    for _ in range(2):
        with pytest.raises(RuntimeError, match="riêng tư"):
            run()
        assert google.members == []
    google.privacy = "private"
    assert run() == "v"
    assert google.sessions == 1


def test_revoked_after_playlist_creation_stops_upload(publish):
    run, google = publish
    with pytest.raises(RuntimeError):
        run(allowed=lambda: not google.playlists)
    assert len(google.playlists) == 1
    assert google.sessions == 0


def test_google_callback_rejects_wrong_state(monkeypatch):
    from threading import Thread
    from urllib.parse import urlsplit

    responses = []

    def browser(url):
        params = parse_qs(urlsplit(url).query)
        callback = params["redirect_uri"][0]
        assert callback.startswith("http://127.0.0.1:")
        assert params["code_challenge_method"] == ["S256"]

        def send():
            with httpx.Client(trust_env=False) as client:
                for state in ["wrong", params["state"][0]]:
                    response = client.get(callback, params={"code": state[:5], "state": state})
                    responses.append(response.status_code)

        thread = Thread(target=send)
        threads.append(thread)
        thread.start()
        return True

    threads = []
    monkeypatch.setattr(youtube.webbrowser, "open", browser)
    code, _, _ = youtube._authorize("client")
    threads[0].join()
    assert responses == [400, 200] and code != "wrong"


@pytest.mark.parametrize("change", ["deleted", "owner", "public"])
def test_cached_playlist_must_still_match_before_upload(publish, change):
    run, google = publish
    with pytest.raises(RuntimeError):
        run(allowed=lambda: not google.playlists)
    if change == "deleted":
        google.playlists.clear()
    elif change == "owner":
        google.playlists[0]["snippet"]["channelId"] = "other"
    with pytest.raises(RuntimeError):
        run(privacy="public" if change == "public" else "private")
    assert not google.sessions


def test_processing_delay_preserves_original_day(publish, tmp_path, monkeypatch):
    run, google = publish
    yt = youtube.YouTube(tmp_path)
    assert yt.uploaded_day("c", "src") is None
    google.status = "uploaded"
    monkeypatch.setattr(youtube, "_today", lambda: "2026-12-16")
    with pytest.raises(RuntimeError, match="xử lý"):
        run()
    assert not google.members
    monkeypatch.setattr(youtube, "_today", lambda: "2026-12-17")
    google.status = "processed"
    assert run() == "v"
    assert yt.uploaded_day("c", "src") == "2026-12-16"


def test_lost_final_ack_preserves_attempt_day(publish, tmp_path, monkeypatch):
    run, google = publish
    google.drop = "video"
    monkeypatch.setattr(youtube, "_today", lambda: "2026-12-16")
    with pytest.raises(RuntimeError):
        run()
    monkeypatch.setattr(youtube, "_today", lambda: "2026-12-17")
    assert run() == "v"
    assert youtube.YouTube(tmp_path).uploaded_day("c", "src") == "2026-12-16"
