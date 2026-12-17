from contextlib import contextmanager
from pathlib import Path
import re
import sys
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.db import Database
from backend.models import DouyinVideoMeta
from backend.updates import (
    MAC_ASSET,
    WINDOWS_ASSET,
    Updater,
    current_version,
    install_command,
    is_newer,
)


class _Response:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://api.github.com")
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=request,
                response=httpx.Response(self.status_code, request=request),
            )

    def json(self) -> dict:
        return self._payload


def _release(tag: str = "v1.3.0", body: str = "Sửa lỗi xuất video") -> dict:
    return {
        "tag_name": tag,
        "body": body,
        "assets": [
            {"name": WINDOWS_ASSET, "browser_download_url": f"https://example.test/{WINDOWS_ASSET}"},
            {"name": MAC_ASSET, "browser_download_url": f"https://example.test/{MAC_ASSET}"},
        ],
    }


class _FakeGet:
    def __init__(self, payload: dict | None = None, error: Exception | None = None) -> None:
        self.payload = payload or _release()
        self.error = error
        self.calls = 0

    def __call__(self, url, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return _Response(self.payload)


class _StreamResponse:
    headers = {"content-length": "6"}

    def raise_for_status(self) -> None:
        pass

    def iter_bytes(self):
        yield b"abc"
        yield b"def"


@contextmanager
def _fake_stream(method, url, **kwargs):
    yield _StreamResponse()


def _code_root(tmp_path: Path, version: str | None = "v1.2.9") -> Path:
    code = tmp_path / "app"
    code.mkdir()
    if version is not None:
        (code / "VERSION").write_text(version + "\n", encoding="utf-8")
    return code


def test_newer_release_is_reported_with_notes(tmp_path):
    updater = Updater(_code_root(tmp_path), tmp_path, "Windows", get=_FakeGet())
    status = updater.status()
    assert status["current"] == "v1.2.9"
    assert status["latest"] == "v1.3.0"
    assert status["newer"] is True
    assert status["notes"] == "Sửa lỗi xuất video"
    assert status["can_install"] is True
    assert status["state"] == "idle"


def test_install_needs_root_and_this_os_asset(tmp_path):
    code = _code_root(tmp_path)
    assert Updater(code, None, "Windows", get=_FakeGet()).status()["can_install"] is False
    only_windows = _release()
    only_windows["assets"] = only_windows["assets"][:1]
    assert Updater(code, tmp_path, "Darwin", get=_FakeGet(only_windows)).status()["can_install"] is False


def test_github_error_is_quiet(tmp_path):
    get = _FakeGet(error=httpx.ConnectError("offline"))
    status = Updater(_code_root(tmp_path), tmp_path, "Windows", get=get).status()
    assert status["newer"] is False
    assert status["message"].startswith("Không kiểm tra được bản mới")


def test_rate_limit_is_quiet(tmp_path):
    class _Forbidden(_FakeGet):
        def __call__(self, url, **kwargs):
            self.calls += 1
            return _Response({}, status_code=403)

    status = Updater(_code_root(tmp_path), tmp_path, "Windows", get=_Forbidden()).status()
    assert status["newer"] is False
    assert status["message"].startswith("Không kiểm tra được bản mới")


def test_dev_build_never_updates(tmp_path):
    code = _code_root(tmp_path, version=None)
    assert current_version(code) == "dev"
    status = Updater(code, tmp_path, "Windows", get=_FakeGet()).status()
    assert status["current"] == "dev"
    assert status["newer"] is False


def test_version_comparison_is_numeric():
    assert is_newer("v1.10.0", "v1.9.9")
    assert not is_newer("v1.2.0", "v1.2.0")
    assert not is_newer("v1.1.9", "v1.2.0")
    assert not is_newer("v9.0.0", "dev")
    assert not is_newer("garbage", "v1.0.0")


def test_answer_is_cached_for_six_hours(tmp_path):
    get = _FakeGet()
    updater = Updater(_code_root(tmp_path), tmp_path, "Windows", get=get)
    updater.status()
    updater.status()
    assert get.calls == 1
    updater.status(refresh=True)
    assert get.calls == 2


def test_install_waits_for_running_jobs(tmp_path):
    polls = []

    def has_jobs():
        polls.append(updater.state)
        return len(polls) <= 2

    spawned = []
    exits = []
    updater = Updater(
        _code_root(tmp_path),
        tmp_path,
        "Windows",
        get=_FakeGet(),
        stream=_fake_stream,
        has_jobs=has_jobs,
        spawn=lambda cmd, **kwargs: spawned.append(cmd),
        exit=exits.append,
        poll_interval=0,
    )
    updater.start()
    updater.join(5)

    installer = tmp_path / "cache" / "updates" / WINDOWS_ASSET
    assert installer.read_bytes() == b"abcdef"
    assert "waiting" in polls
    assert spawned == [install_command("Windows", installer, tmp_path, None, 0)]
    assert exits == [75]
    assert updater.status()["progress"] == 1.0


def test_download_error_is_reported(tmp_path):
    @contextmanager
    def broken_stream(method, url, **kwargs):
        raise httpx.ReadError("connection reset")
        yield  # pragma: no cover

    exits = []
    updater = Updater(
        _code_root(tmp_path), tmp_path, "Windows", get=_FakeGet(), stream=broken_stream,
        exit=exits.append, poll_interval=0,
    )
    updater.start()
    updater.join(5)
    status = updater.status()
    assert status["state"] == "error"
    assert status["message"]
    assert exits == []


def test_windows_command_survives_spaces_and_vietnamese():
    root = Path(r"D:\Phần mềm\Douyin Thai")
    installer = root / "cache" / "updates" / WINDOWS_ASSET
    cmd = install_command("Windows", installer, root, None, 123)
    assert cmd[0] == str(installer)
    assert f"/DIR={root}" in cmd
    assert cmd[1:5] == ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"]


@pytest.mark.skipif(sys.platform == "win32", reason="the Mac script uses POSIX paths")
def test_mac_script_quotes_paths(tmp_path):
    root = tmp_path / "Douyin Thai"
    dmg = root / "cache" / "updates" / MAC_ASSET
    dmg.parent.mkdir(parents=True)
    cmd = install_command("Darwin", dmg, root, Path("/Applications/Douyin Thai.app"), 4321)
    assert cmd[0] == "/bin/bash"
    script = Path(cmd[1])
    assert script.parent == dmg.parent
    text = script.read_text(encoding="utf-8")
    assert "'/Applications/Douyin Thai.app'" in text
    assert "xattr -dr com.apple.quarantine" in text
    assert "4321" in text
    assert "hdiutil attach -nobrowse -readonly -mountpoint" in text
    assert "ditto" in text and "open " in text


_FAKE_TOOLS = {
    "hdiutil": """#!/bin/bash
echo "hdiutil $*" >> "$FAKE_CALLS"
if [ "$1" = attach ]; then
  [ -n "$FAKE_ATTACH_FAILS" ] && exit 1
  mkdir -p "$5/DouyinThaiSubtitles.app/Contents" && echo new > "$5/DouyinThaiSubtitles.app/Contents/version"
elif [ "$1" = detach ]; then
  rm -rf "$2/DouyinThaiSubtitles.app"
fi
""",
    "ditto": """#!/bin/bash
echo "ditto $*" >> "$FAKE_CALLS"
if [ -n "$FAKE_DITTO_FAILS" ]; then mkdir -p "$2"; exit 1; fi
cp -R "$1" "$2"
""",
    "open": """#!/bin/bash
echo "$1" >> "$FAKE_OPENED"
cat "$1/Contents/version" >> "$FAKE_OPENED"
""",
    "xattr": "#!/bin/bash\nexit 0\n",
}


def _run_mac_script(tmp_path, **fail):
    import os
    import subprocess

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in _FAKE_TOOLS.items():
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    root = tmp_path / "Phần mềm" / "Douyin Thai"
    dmg = root / "cache" / "updates" / MAC_ASSET
    dmg.parent.mkdir(parents=True)
    dmg.write_bytes(b"dmg")
    bundle = tmp_path / "Ứng dụng" / "Douyin Thai.app"
    (bundle / "Contents").mkdir(parents=True)
    (bundle / "Contents" / "version").write_text("old\n", encoding="utf-8")
    gone = subprocess.Popen(["true"])
    gone.wait()
    cmd = install_command("Darwin", dmg, root, bundle, gone.pid)
    (tmp_path / "tmp").mkdir()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TMPDIR": str(tmp_path / "tmp"),
        "FAKE_CALLS": str(tmp_path / "calls.txt"),
        "FAKE_OPENED": str(tmp_path / "opened.txt"),
        **{f"FAKE_{key.upper()}_FAILS": "1" for key, value in fail.items() if value},
    }
    result = subprocess.run(cmd, env=env, timeout=60)
    opened = (tmp_path / "opened.txt").read_text(encoding="utf-8").split("\n") if (tmp_path / "opened.txt").exists() else []
    calls = (tmp_path / "calls.txt").read_text(encoding="utf-8")
    log = (root / "logs" / "update.log").read_text(encoding="utf-8")
    return result.returncode, bundle, opened, calls, log


@pytest.mark.skipif(sys.platform == "win32", reason="runs the Mac bash script")
def test_mac_script_swaps_in_the_new_app_and_opens_it(tmp_path):
    code, bundle, opened, calls, log = _run_mac_script(tmp_path)
    assert code == 0
    assert (bundle / "Contents" / "version").read_text(encoding="utf-8") == "new\n"
    assert not Path(f"{bundle}.new").exists() and not Path(f"{bundle}.old").exists()
    assert opened[:2] == [str(bundle), "new"]
    assert "-readonly" in calls and "hdiutil detach" in calls
    assert not list((tmp_path / "tmp").iterdir())  # mountpoint removed
    assert re.search(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d .*", log, re.M)


@pytest.mark.skipif(sys.platform == "win32", reason="runs the Mac bash script")
def test_mac_script_keeps_and_reopens_the_old_app_when_copying_fails(tmp_path):
    code, bundle, opened, calls, log = _run_mac_script(tmp_path, ditto=True)
    assert code != 0
    assert (bundle / "Contents" / "version").read_text(encoding="utf-8") == "old\n"
    assert not Path(f"{bundle}.new").exists()
    assert opened[:2] == [str(bundle), "old"]
    assert "hdiutil detach" in calls
    assert "FAILED: ditto failed" in log


@pytest.mark.skipif(sys.platform == "win32", reason="runs the Mac bash script")
def test_mac_script_reopens_the_old_app_when_the_dmg_does_not_attach(tmp_path):
    code, bundle, opened, calls, log = _run_mac_script(tmp_path, attach=True)
    assert code != 0
    assert (bundle / "Contents" / "version").read_text(encoding="utf-8") == "old\n"
    assert opened[:2] == [str(bundle), "old"]
    assert "ditto" not in calls
    assert "FAILED" in log


def test_has_active_jobs(tmp_path):
    db = Database(tmp_path / "app.db")
    db.init_db()
    assert db.has_active_jobs() is False
    video_id = db.upsert_video(
        DouyinVideoMeta(
            douyin_id="740000000001",
            title="Clip",
            like_count=1,
            duration_sec=10.0,
            cover_url="https://example.com/c.jpg",
            video_url="https://example.com/v.mp4",
        )
    )
    job = db.create_job(video_id, "render")
    assert db.has_active_jobs() is True
    db.update_job(job, "done", 100, "")
    assert db.has_active_jobs() is False


def test_post_update_without_root_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("DOUYIN_THAI_ROOT", raising=False)
    app = create_app(root_dir=tmp_path)
    app.state.updater._get = _FakeGet()
    client = TestClient(app)
    status = client.get("/api/update?refresh=1").json()
    assert status["can_install"] is False
    response = client.post("/api/update")
    assert response.status_code == 409
    assert response.json()["detail"]


def test_lifespan_warms_the_update_cache(tmp_path, monkeypatch):
    monkeypatch.delenv("DOUYIN_THAI_ROOT", raising=False)
    code = _code_root(tmp_path)
    app = create_app(root_dir=code, data_root=tmp_path)
    get = _FakeGet()
    app.state.updater._get = get
    with TestClient(app) as client:
        for _ in range(100):
            if get.calls:
                break
            time.sleep(0.02)
        assert get.calls == 1
        assert client.get("/api/update").json()["latest"] == "v1.3.0"
    assert get.calls == 1


def test_update_waits_for_a_series_episode_still_downloading(tmp_path, monkeypatch):
    import threading

    import backend.automation as automation
    from backend.series import LOCAL

    monkeypatch.delenv("DOUYIN_THAI_ROOT", raising=False)
    app = create_app(root_dir=_code_root(tmp_path), data_root=tmp_path)
    studio = app.state.studio
    studio.store.set(enabled="1")
    studio.store.register({"mix_id": "m1", "author_id": "a1", "author": "A", "title": "Bộ 1", "total": 1})
    studio.store.approve(LOCAL, "m1", True)
    studio.store.sync("m1", [{"number": 1, "douyin_id": "7400000000001", "title": "Tập 1"}])

    started, release = threading.Event(), threading.Event()

    class _SlowSource:
        def download(self, video_key, target):
            started.set()
            release.wait(5)
            raise RuntimeError("stop the test episode")

    monkeypatch.setattr(studio, "source", lambda interactive=False: _SlowSource())
    monkeypatch.setattr(automation.shutil, "disk_usage", lambda path: type("U", (), {"free": 10 * 1024**4})())
    runner = threading.Thread(target=studio.tick)
    runner.start()
    try:
        assert started.wait(5)
        assert app.state.db.has_active_jobs() is False  # no job row while the source downloads
        assert app.state.updater._has_jobs() is True
    finally:
        release.set()
        runner.join(5)
    assert app.state.updater._has_jobs() is False


def test_update_waits_for_a_find_scan(tmp_path, monkeypatch):
    monkeypatch.delenv("DOUYIN_THAI_ROOT", raising=False)
    app = create_app(root_dir=_code_root(tmp_path), data_root=tmp_path)
    assert app.state.updater._has_jobs() is False
    with app.state.finder._lock:
        assert app.state.updater._has_jobs() is True


def test_windows_installer_breaks_away_from_the_server_job(tmp_path):
    # The venv python.exe runs the server inside a kill-on-close job; the installer must outlive it.
    calls = []

    def spawn(cmd, **kwargs):
        calls.append(kwargs["creationflags"])
        if kwargs["creationflags"] & 0x01000000 and len(calls) == 1:
            raise PermissionError("job does not allow breakaway")

    exits = []
    updater = Updater(
        _code_root(tmp_path), tmp_path, "Windows", get=_FakeGet(), stream=_fake_stream,
        has_jobs=lambda: False, spawn=spawn, exit=exits.append, poll_interval=0,
    )
    updater.start()
    updater.join(5)
    assert calls[0] & 0x01000000  # CREATE_BREAKAWAY_FROM_JOB asked first
    assert not calls[1] & 0x01000000  # refused: plain detached spawn
    assert exits == [75]


def _counting_stream(counter):
    @contextmanager
    def stream(method, url, **kwargs):
        counter.append(url)
        yield _StreamResponse()
    return stream


def test_prefetch_downloads_and_waits_for_restart(tmp_path):
    downloads, spawned, exits = [], [], []
    updater = Updater(
        _code_root(tmp_path), tmp_path, "Windows", get=_FakeGet(), stream=_counting_stream(downloads),
        spawn=lambda cmd, **kw: spawned.append(cmd), exit=exits.append, poll_interval=0,
    )
    updater.status()
    updater.prefetch()
    updater.join(5)
    status = updater.status()
    assert status["state"] == "ready"
    assert status["message"] == "Bản mới đã tải xong. Bấm Khởi động lại để cập nhật."
    assert (tmp_path / "cache" / "updates" / WINDOWS_ASSET).read_bytes() == b"abcdef"
    assert spawned == [] and exits == []
    updater.prefetch()  # a later check does not download again
    updater.join(5)
    assert len(downloads) == 1

    updater.start()  # "Khởi động lại": no second download
    updater.join(5)
    assert len(downloads) == 1
    assert spawned and exits == [75]


def test_restart_clicked_during_the_download_installs_when_it_ends(tmp_path):
    gate = threading.Event()
    spawned, exits = [], []

    @contextmanager
    def slow_stream(method, url, **kwargs):
        gate.wait(5)
        yield _StreamResponse()

    updater = Updater(
        _code_root(tmp_path), tmp_path, "Windows", get=_FakeGet(), stream=slow_stream,
        spawn=lambda cmd, **kw: spawned.append(cmd), exit=exits.append, poll_interval=0,
    )
    updater.status()
    updater.prefetch()
    updater.start()
    assert updater.status()["install_requested"] is True
    gate.set()
    updater.join(5)
    assert exits == [75] and spawned


def test_prefetch_does_nothing_without_a_newer_release(tmp_path):
    downloads = []
    updater = Updater(_code_root(tmp_path, "v1.3.0"), tmp_path, "Windows", get=_FakeGet(), stream=_counting_stream(downloads))
    updater.status()
    updater.prefetch()
    updater.join(5)
    assert downloads == [] and updater.status()["state"] == "idle"


def test_failed_prefetch_is_not_retried_by_itself(tmp_path):
    calls = []

    @contextmanager
    def broken(method, url, **kwargs):
        calls.append(url)
        raise httpx.ReadError("reset")
        yield  # pragma: no cover

    updater = Updater(_code_root(tmp_path), tmp_path, "Windows", get=_FakeGet(), stream=broken)
    updater.status()
    updater.prefetch()
    updater.join(5)
    updater.prefetch()
    updater.join(5)
    assert len(calls) == 1 and updater.status()["state"] == "error"
