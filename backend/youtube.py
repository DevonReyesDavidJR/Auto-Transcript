"""YouTube desktop login and crash-safe publication for the single series worker."""
import base64
import ctypes as ct
import hashlib
import json
import secrets
import sqlite3
import time
import webbrowser
from collections.abc import Callable
from contextlib import closing
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

API = "https://www.googleapis.com/youtube/v3/"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
SERVICE = b"douyin-thai-shorts.youtube"
ACCOUNT = b"desktop"
UNCERTAIN = "Chưa xác minh được kết quả trên YouTube. Chờ đồng bộ rồi thử đối chiếu lại."


def _keychain(value=...):
    # Use Security.framework so secrets never appear in subprocess arguments.
    lib = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    key = (None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT)
    size, data, item = ct.c_uint32(), ct.c_void_p(), ct.c_void_p()
    status = lib.SecKeychainFindGenericPassword(
        *key, ct.byref(size), ct.byref(data), ct.byref(item))
    if status not in (0, -25300):  # errSecItemNotFound
        raise RuntimeError(f"Không đọc được Keychain ({status}).")
    try:
        if value is ...:
            if status:
                raise RuntimeError("Hãy kết nối lại YouTube.")
            return json.loads(ct.string_at(data, size.value))
        if value is None:
            if status:
                return
            status = lib.SecKeychainItemDelete(item)
        else:
            raw = json.dumps(value).encode()
            if status:
                status = lib.SecKeychainAddGenericPassword(*key, len(raw), raw, None)
            else:
                status = lib.SecKeychainItemModifyAttributesAndData(item, None, len(raw), raw)
        if status:
            raise RuntimeError(f"Không cập nhật được Keychain ({status}).")
    finally:
        if data:
            lib.SecKeychainItemFreeContent(None, data)
        if item:
            lib.CFRelease(item)


def _credentials():
    return _keychain()


def _save_credentials(value):
    _keychain(value)


def _authorize(client_id):
    state = secrets.token_urlsafe()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # do not log authorization codes

        def do_GET(self):
            query = parse_qs(urlsplit(self.path).query)
            if query.get("state") != [state]:
                self.send_error(400)
                return
            result["code"] = query.get("code", [None])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Return to Auto Transcript. You may close this tab.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        redirect = f"http://127.0.0.1:{server.server_port}/"
        params = urlencode(dict(client_id=client_id, redirect_uri=redirect, response_type="code",
                                scope="https://www.googleapis.com/auth/youtube",
                                access_type="offline", prompt="consent select_account",
                                state=state, code_challenge_method="S256",
                                code_challenge=challenge.decode().rstrip("=")))
        if not webbrowser.open("https://accounts.google.com/o/oauth2/v2/auth?" + params):
            raise RuntimeError("Không mở được trình duyệt.")
        server.timeout = 1
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if not result.get("code"):
        raise RuntimeError("Đăng nhập Google bị hủy hoặc hết hạn.")
    return result["code"], redirect, verifier


def _request(client, method, url, **kwargs):
    try:
        return client.request(method, url, **kwargs)
    except httpx.HTTPError:
        raise RuntimeError("Mất kết nối YouTube. Thử lại để đối chiếu.") from None


def _check(response):
    if not response.is_success:
        try:
            reason = response.json()["error"]["errors"][0]["reason"]
        except (ValueError, TypeError, IndexError, KeyError):
            reason = "Kiểm tra quyền, hạn mức và kết nối Google"
        raise RuntimeError(f"YouTube {response.status_code} — {reason}")


def _token(client, **fields):
    response = _request(client, "POST", "https://oauth2.googleapis.com/token", data=fields)
    _check(response)
    return response.json()


def _today():
    return date.today().isoformat()


def _items(client, resource, **query):
    if "id" not in query:
        query["maxResults"] = 50
    seen = set()
    while True:
        response = _request(client, "GET", API + resource, params=query)
        _check(response)
        page = response.json()
        yield from page.get("items", [])
        token = page.get("nextPageToken")
        if not token:
            return
        if token in seen:
            raise RuntimeError(UNCERTAIN)
        seen.add(token)
        query["pageToken"] = token


def _channel(client, token):
    client.headers["Authorization"] = "Bearer " + token["access_token"]
    channels = list(_items(client, "channels", mine="true", part="snippet,contentDetails"))
    if len(channels) != 1:
        raise RuntimeError("Hãy đăng nhập và chọn một kênh YouTube.")
    return channels[0]


class YouTube:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.db = data_dir / "youtube.sqlite3"
        self.db.touch(mode=0o600, exist_ok=True)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS journal (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def _read(self, *key):
        with closing(sqlite3.connect(self.db)) as db:
            row = db.execute("SELECT value FROM journal WHERE key=?", (json.dumps(key),)).fetchone()
            return json.loads(row[0]) if row else None

    def _write(self, value, *key):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT OR REPLACE INTO journal VALUES (?, ?)", (json.dumps(key), json.dumps(value)))

    def has_client(self) -> bool:
        return bool(self._read("client"))

    def _client_fields(self, client_json: str) -> dict:
        if not client_json:
            if not self.has_client():
                raise ValueError("Hãy chọn tệp JSON OAuth của Google trước.")
            saved = _credentials()
            return {key: saved[key] for key in ("client_id", "client_secret")}
        try:
            installed = json.loads(client_json)["installed"]
            fields = {key: installed[key] for key in ("client_id", "client_secret")}
            if not all(isinstance(v, str) and v for v in fields.values()):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise ValueError("Cần JSON OAuth loại Desktop app của Google.") from None
        if not self.account():
            # Remember the app now, so a cancelled login does not ask for the file again.
            _save_credentials(fields)
            self._write(True, "client")
        return fields

    def connect(self, client_json: str = "") -> dict:
        fields = self._client_fields(client_json)
        code, redirect, verifier = _authorize(fields["client_id"])
        with httpx.Client(timeout=30) as client:
            token = _token(client, **fields, grant_type="authorization_code", code=code,
                           redirect_uri=redirect, code_verifier=verifier)
            channel = _channel(client, token)
        if not token.get("refresh_token"):
            raise RuntimeError("Thiếu quyền truy cập ngoại tuyến. Hãy kết nối lại.")
        _save_credentials({**fields, "refresh_token": token["refresh_token"]})
        self._write(True, "client")
        account = {"id": channel["id"], "title": channel["snippet"]["title"]}
        self._write(account, "account")
        return account

    def account(self) -> dict | None:
        return self._read("account")

    def disconnect(self):
        self._write(None, "account")
        # Forget the login but keep the OAuth app for the next one.
        try:
            saved = _credentials()
        except RuntimeError:
            self._write(None, "client")
            return
        _save_credentials({key: saved[key] for key in ("client_id", "client_secret")})
        self._write(True, "client")

    def uploaded_day(self, channel_id: str, douyin_id: str) -> str | None:
        state = self._read("video", channel_id, douyin_id)
        return state.get("day") if state and state.get("id") else None

    def publish(self, channel_id: str, mix_id: str, douyin_id: str, path: Path,
                playlist_title: str, title: str, description: str, position: int,
                privacy: str, allowed: Callable[[], bool]) -> str:
        def guard():
            if not allowed():
                raise RuntimeError("Tạm dừng hoặc đã thu hồi quyền đăng.")

        guard()
        with httpx.Client(timeout=90) as client:
            channel = _channel(client, _token(client, grant_type="refresh_token", **_credentials()))
            if channel["id"] != channel_id:
                raise RuntimeError("Kênh YouTube đã thay đổi. Hãy xác nhận lại.")
            playlist = self._playlist(client, guard, channel_id, mix_id, playlist_title, privacy)
            video = self._upload(client, guard, channel, douyin_id, path, title, description, privacy)
            details = list(_items(client, "videos", part="status", id=video))
            if len(details) != 1:
                raise RuntimeError(UNCERTAIN)
            status = details[0]["status"]
            if status.get("privacyStatus") != privacy:
                raise RuntimeError("YouTube áp dụng chế độ riêng tư khác. Kiểm tra dự án và video " + video)
            if status.get("uploadStatus") in ("failed", "rejected", "deleted"):
                raise RuntimeError("YouTube không chấp nhận video " + video)
            if status.get("uploadStatus") != "processed":
                raise RuntimeError("YouTube đang xử lý video " + video + ". Hãy thử lại sau.")
            self._membership(client, guard, playlist, video, position)
            return video

    def _playlist(self, client, guard, channel, mix, title, privacy):
        key = ("playlist", channel, mix)
        state = self._read(*key)
        if state:
            if state.get("id"):
                matches = list(_items(client, "playlists", id=state["id"], part="snippet,status"))
            else:
                matches = [p for p in _items(client, "playlists", mine="true", part="snippet,status")
                           if p["snippet"].get("description") == state["marker"]]
            if len(matches) != 1 or (state.get("id") and matches[0]["id"] != state["id"]):
                raise RuntimeError("Không xác minh được playlist YouTube. Kiểm tra lại playlist.")
            item = matches[0]
        else:
            marker = "ชุด " + secrets.token_hex(8)
            guard()
            self._write({"marker": marker}, *key)
            response = _request(client, "POST", API + "playlists", params={"part": "snippet,status"},
                                json={"snippet": {"title": title[:150], "description": marker},
                                      "status": {"privacyStatus": privacy}})
            self._check_insert(response, key)
            item = response.json()
        playlist = item["id"]
        if item["snippet"].get("channelId") != channel:
            raise RuntimeError("Playlist không thuộc kênh đã chọn.")
        self._write({"id": playlist}, *key)
        if item["status"].get("privacyStatus") != privacy:
            raise RuntimeError(f"Hãy đặt quyền riêng tư của playlist {playlist} thành {privacy} trên YouTube.")
        return playlist

    def _check_insert(self, response, key):
        if response.status_code in (400, 401, 403, 404, 429):
            self._write(None, *key)  # definite rejection, safe to retry later
        _check(response)

    def _membership(self, client, guard, playlist, video, position):
        key = ("membership", playlist, video)
        matches = list(_items(client, "playlistItems", part="snippet", playlistId=playlist, videoId=video))
        if matches:
            if len(matches) != 1:
                raise RuntimeError(UNCERTAIN)
            item = matches[0]
        elif self._read(*key):
            raise RuntimeError(UNCERTAIN)
        else:
            guard()
            self._write({"pending": True}, *key)
            snippet = {"playlistId": playlist, "position": position,
                       "resourceId": {"kind": "youtube#video", "videoId": video}}
            response = _request(client, "POST", API + "playlistItems", params={"part": "snippet"},
                                json={"snippet": snippet})
            self._check_insert(response, key)
            item = response.json()
        if item["snippet"]["position"] != position:
            raise RuntimeError("Sai thứ tự tập. Hãy chỉnh vị trí trong playlist YouTube.")
        self._write({"id": item["id"], "position": position}, *key)

    def _upload(self, client, guard, channel, source, path, title, description, privacy):
        key = ("video", channel["id"], source)
        state = self._read(*key)
        if state and state.get("id"):
            return state["id"]
        if not state:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            marker = "รหัส " + secrets.token_hex(8)
            snippet = {"title": title[:100], "description": description[:1600] + "\n\n" + marker}
            size = path.stat().st_size
            if not size:
                raise ValueError("Video trống.")
            guard()
            response = _request(client, "POST", UPLOAD, params={"part": "snippet,status", "uploadType": "resumable"},
                                headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                                json={"snippet": snippet, "status": {"privacyStatus": privacy}})
            _check(response)
            state = {"url": response.headers["location"], "marker": marker, "size": size,
                     "digest": digest, "privacy": privacy}
            self._write(state, *key)
            offset = 0
        else:
            size = state["size"]
            guard()
            response = _request(client, "PUT", state["url"], headers={"Content-Range": f"bytes */{size}"}, content=b"")
            if response.status_code in (404, 410):
                uploads = channel["contentDetails"]["relatedPlaylists"]["uploads"]
                matches = [i["snippet"]["resourceId"]["videoId"]
                           for i in _items(client, "playlistItems", playlistId=uploads, part="snippet")
                           if state["marker"] in i["snippet"].get("description", "")]
                if len(matches) != 1:
                    raise RuntimeError(UNCERTAIN)
                self._write({"id": matches[0], "day": state.get("attempt_day")}, *key)
                return matches[0]
            if response.status_code != 308:
                return self._completed(response, key, state.get("attempt_day"))
            offset = _offset(response)
            with path.open("rb") as stream:
                if privacy != state["privacy"] or hashlib.file_digest(stream, "sha256").hexdigest() != state["digest"]:
                    raise RuntimeError("Tệp hoặc chế độ riêng tư đã đổi giữa phiên tải.")
        with path.open("rb") as stream:
            while offset < size:
                stream.seek(offset)
                chunk = stream.read(8 * 1024 * 1024)
                if not chunk:
                    raise RuntimeError("Video không đầy đủ.")
                guard()
                # If the last response is lost, a later probe cannot tell us
                # when the request reached Google. Preserve its local date.
                if offset + len(chunk) == size:
                    state["attempt_day"] = _today()
                    self._write(state, *key)
                response = _request(client, "PUT", state["url"], content=chunk,
                                    headers={"Content-Type": "video/mp4",
                                             "Content-Range": f"bytes {offset}-{offset + len(chunk) - 1}/{size}"})
                if response.status_code != 308:
                    return self._completed(response, key, _today())
                new_offset = _offset(response)
                if new_offset <= offset:
                    raise RuntimeError(UNCERTAIN)
                offset = new_offset
        raise RuntimeError(UNCERTAIN)

    def _completed(self, response, key, day):
        _check(response)
        video = response.json()
        self._write({"id": video["id"], "day": day}, *key)
        return video["id"]


def _offset(response):
    return int(response.headers["Range"].split("-")[-1]) + 1 if "Range" in response.headers else 0
