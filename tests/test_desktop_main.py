import json
import socket
import subprocess
import threading
from pathlib import Path

import pytest

from desktop import main as main_mod
from desktop.layout import Layout
from desktop.steps import Step


class FakeProc:
    """A server process: `code` is what wait() returns; None means it keeps running until terminated."""

    def __init__(self, code=None, ignores_terminate=False):
        self.code = code
        self.ignores_terminate = ignores_terminate
        self.terminated = False
        self.killed = False
        self.wait_timeouts = []

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        self.wait_timeouts.append(timeout)
        if self.code is None:
            if timeout is None:
                raise AssertionError("wait() would block forever")
            raise subprocess.TimeoutExpired("server", timeout)
        return self.code

    def terminate(self):
        self.terminated = True
        if not self.ignores_terminate:
            self.code = -15

    def kill(self):
        self.killed = True
        self.code = -9


class FakePopen:
    def __init__(self, *procs):
        self.procs = list(procs)
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append({"args": [str(a) for a in args], **kwargs})
        return self.procs.pop(0)


class FakeWindow:
    def __init__(self):
        self.js = []
        self.html = []
        self.urls = []
        self.destroyed = False

    def evaluate_js(self, script):
        self.js.append(script)

    def load_html(self, html):
        self.html.append(html)

    def load_url(self, url):
        self.urls.append(url)

    def destroy(self):
        self.destroyed = True

    def last_state(self):
        script = self.js[-1]
        assert script.startswith("render(") and script.endswith(")")
        return json.loads(script[len("render("):-1])


class Deferred:
    """Thread starter that only records: the test decides when (and whether) a background job runs."""

    def __init__(self):
        self.jobs = []

    def __call__(self, fn):
        self.jobs.append(fn)

    def run_all(self):
        while self.jobs:
            self.jobs.pop(0)()


def done_step(key):
    return Step(key, key, lambda layout: True, lambda layout, report: None)


def make_session(tmp_path, popen, start_thread, steps=None, ready=True):
    layout = Layout(tmp_path / "Phần mềm root", system="Linux")
    window = FakeWindow()
    session = main_mod.Session(
        layout,
        steps if steps is not None else [done_step("payload"), done_step("libraries")],
        window,
        port=8765,
        popen=popen,
        ready=lambda port, timeout=120, proc=None: ready,
        start_thread=start_thread,
        environ={"PATH": "/usr/bin"},
    )
    return session, window, layout


def test_start_server_runs_uvicorn_from_the_venv_into_the_log(tmp_path):
    layout = Layout(tmp_path / "Phần mềm root", system="Windows")
    popen = FakePopen(FakeProc())
    main_mod.start_server(layout, 8123, popen=popen, environ={"PATH": "C:\\Windows"})
    call = popen.calls[0]
    assert call["args"] == [str(layout.venv_python), "-m", "uvicorn", "backend.api.app:app", "--host", "127.0.0.1", "--port", "8123"]
    assert call["cwd"] == str(layout.app)
    assert call["creationflags"] == 0x08000000
    assert call["stdout"] is call["stderr"]
    assert Path(call["stdout"].name) == layout.logs / "server.log"
    assert "a" in call["stdout"].mode
    assert call["env"]["DOUYIN_THAI_ROOT"] == str(layout.root)
    assert "DOUYIN_THAI_APP_BUNDLE" not in call["env"]


def test_server_env_on_mac_names_the_app_bundle(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    exe = Path("/Applications/Douyin Thai.app/Contents/MacOS/DouyinThaiSubtitles")
    env = main_mod.server_env(layout, {"PATH": "/usr/bin", "_PYI_APPLICATION_HOME_DIR": "x"}, executable=exe)
    assert env["DOUYIN_THAI_APP_BUNDLE"] == str(Path("/Applications/Douyin Thai.app"))
    assert "_PYI_APPLICATION_HOME_DIR" not in env


def test_exit_code_75_closes_for_update(tmp_path):
    popen = FakePopen(FakeProc(code=75))
    deferred = Deferred()
    session, window, layout = make_session(tmp_path, popen, start_thread=deferred)
    session.start()
    assert window.urls == ["http://127.0.0.1:8765"]
    assert not window.destroyed
    deferred.run_all()  # the watcher sees exit code 75
    assert window.destroyed
    assert window.html == [], "no error page"

    other, other_window, _ = make_session(tmp_path, FakePopen(), start_thread=Deferred())
    assert other.on_server_exit(75) == "update"
    assert other_window.destroyed


def test_crash_shows_error_with_retry(tmp_path):
    crashed, healthy = FakeProc(code=1), FakeProc()
    popen = FakePopen(crashed, healthy)
    deferred = Deferred()
    session, window, layout = make_session(tmp_path, popen, start_thread=deferred)
    session.start()
    deferred.run_all()  # the watcher sees the crash
    assert not window.destroyed
    assert window.html, "the setup page is shown again"
    state = window.last_state()
    assert state["error"]
    session.retry()
    assert len(popen.calls) == 2
    assert window.urls[-1] == "http://127.0.0.1:8765"


def test_failed_step_shows_error_and_retry_runs_it_again(tmp_path):
    attempts = []

    def flaky(layout, report):
        attempts.append(1)
        report(0.5, "Đang tải")
        if len(attempts) == 1:
            raise RuntimeError("mất mạng")

    steps = [done_step("payload"), Step("libraries", "x", lambda layout: len(attempts) > 1, flaky)]
    popen = FakePopen(FakeProc())
    session, window, layout = make_session(tmp_path, popen, start_thread=Deferred(), steps=steps)
    session.start()
    state = window.last_state()
    assert state["error"] == "mất mạng"
    assert state["current"] == "libraries"
    assert [(s["key"], s["state"]) for s in state["steps"]] == [("payload", "done"), ("libraries", "error")]
    assert state["steps"][1]["label"] == "Python và thư viện AI (~3 GB, lần đầu)"
    assert popen.calls == []
    session.retry()
    assert len(attempts) == 2
    assert len(popen.calls) == 1


def test_payload_step_stops_a_running_server_first(tmp_path):
    seen = []
    running = FakeProc()
    popen = FakePopen(running, FakeProc())
    session, window, layout = make_session(tmp_path, popen, start_thread=Deferred())
    session.start()
    session.steps = [Step("payload", "x", lambda layout: False, lambda layout, report: seen.append(running.terminated))]
    assert session.run_steps()
    assert seen == [True]


def test_closing_the_window_stops_the_server(tmp_path):
    proc = FakeProc(ignores_terminate=True)
    deferred = Deferred()
    session, window, layout = make_session(tmp_path, FakePopen(proc), start_thread=deferred)
    session.start()
    session.close()
    assert proc.terminated and proc.killed
    assert 10 in proc.wait_timeouts
    deferred.run_all()  # the watcher sees the exit but the window is gone: no error page
    assert window.html == []


def listening_socket():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    return s


def launch(root, tmp_path):
    messages, windows = [], []

    def gui(html, js_api, started, closed):
        windows.append(html)
        closed()

    code = main_mod.main(["--root", str(root), "--payload", str(tmp_path / "payload")], notify=messages.append, gui=gui)
    assert code == 0
    return messages, windows


def test_second_launch_reports_the_open_app(tmp_path):
    root = tmp_path / "Phần mềm root"
    root.mkdir()
    beacon = main_mod.Beacon(root / "launcher.lock")
    try:
        messages, windows = launch(root, tmp_path)
    finally:
        beacon.close()
    assert messages == ["Douyin → Thai Studio đang mở ở một cửa sổ khác."]
    assert windows == []
    assert not (root / "launcher.lock").exists()


@pytest.mark.parametrize("token", ["", " abc123"])
def test_lock_port_taken_by_another_program_is_ignored(tmp_path, token):
    root = tmp_path / "root"
    root.mkdir()
    stop = threading.Event()
    with listening_socket() as other:
        other.settimeout(0.1)

        def serve():
            while not stop.is_set():
                try:
                    conn, _ = other.accept()
                except OSError:
                    continue
                with conn:
                    conn.sendall(b"HTTP/1.0 200 OK\r\n\r\nsomething else\n")

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        (root / "launcher.lock").write_text(f"{other.getsockname()[1]}{token}", encoding="utf-8")
        try:
            messages, windows = launch(root, tmp_path)
        finally:
            stop.set()
            thread.join()
    assert messages == []
    assert len(windows) == 1


@pytest.mark.parametrize("token", ["", " abc123"])
def test_lock_port_that_says_nothing_is_ignored(tmp_path, token):
    root = tmp_path / "root"
    root.mkdir()
    with listening_socket() as other:  # accepts (backlog) but never answers
        (root / "launcher.lock").write_text(f"{other.getsockname()[1]}{token}", encoding="utf-8")
        messages, windows = launch(root, tmp_path)
    assert messages == []
    assert len(windows) == 1


def test_lock_with_the_wrong_token_is_ignored(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    beacon = main_mod.Beacon(root / "launcher.lock")
    try:
        port = (root / "launcher.lock").read_text(encoding="utf-8").split()[0]
        (root / "launcher.lock").write_text(f"{port} not-the-token", encoding="utf-8")
        assert main_mod.other_instance(Layout(root, system="Linux")) is False
    finally:
        beacon.close()


def test_stale_lock_is_ignored(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    with listening_socket() as s:
        dead = s.getsockname()[1]
    (root / "launcher.lock").write_text(str(dead), encoding="utf-8")
    messages, seen = [], []

    def gui(html, js_api, started, closed):
        seen.append((root / "launcher.lock").read_text(encoding="utf-8"))
        closed()

    code = main_mod.main(["--root", str(root), "--payload", str(tmp_path / "payload")], notify=messages.append, gui=gui)
    assert code == 0
    assert messages == []
    assert len(seen) == 1 and seen[0] != str(dead)
    assert not (root / "launcher.lock").exists()


def test_free_port_is_bindable():
    port = main_mod.free_port()
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def test_setup_page_has_the_vietnamese_controls():
    html = main_mod.setup_page({"steps": [], "current": None, "progress": None, "message": "", "error": None})
    assert "Thử lại" in html and "Mở thư mục log" in html
    assert "function render" in html


# --- updating from the setup page ---------------------------------------------------------------

from desktop import update as update_mod  # noqa: E402


def _release(tag="v9.9.9"):
    return {
        "tag_name": tag,
        "assets": [{"name": update_mod.WINDOWS_ASSET, "browser_download_url": "https://example.test/setup.exe"}],
    }


def make_updater(layout, fetch=None, download=None, spawn=None, current="v1.2.11"):
    def fake_download(url, dest, report):
        report(0.5, "Đang tải")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"setup")

    return main_mod.LauncherUpdate(
        layout, current, "Windows",
        fetch=fetch or (lambda: _release()),
        download=download or fake_download,
        spawn=spawn or (lambda cmd, **kw: None),
        pid=4242,
    )


def test_setup_page_offers_a_newer_version(tmp_path):
    session, window, layout = make_session(tmp_path, FakePopen(), start_thread=Deferred())
    session.updater = make_updater(layout)
    session.check_updates()
    update = window.last_state()["update"]
    assert update == {"latest": "v9.9.9", "state": "available", "progress": None, "message": "Có bản mới v9.9.9"}


@pytest.mark.parametrize("fetch", [lambda: _release("v1.2.11"), lambda: (_ for _ in ()).throw(OSError("offline"))])
def test_no_offer_when_up_to_date_or_offline(tmp_path, fetch):
    session, window, layout = make_session(tmp_path, FakePopen(), start_thread=Deferred())
    session.updater = make_updater(layout, fetch=fetch)
    session.check_updates()
    assert session.state()["update"] is None


def test_update_button_installs_and_closes_the_window(tmp_path):
    spawned = []
    proc = FakeProc()
    session, window, layout = make_session(tmp_path, FakePopen(proc), start_thread=Deferred())
    session.start()  # server running
    session.updater = make_updater(layout, spawn=lambda cmd, **kw: spawned.append((cmd, kw)))
    session.check_updates()
    session.install_update()
    installer = layout.root / "cache" / "updates" / update_mod.WINDOWS_ASSET
    assert installer.read_bytes() == b"setup"
    assert spawned[0][0] == update_mod.install_command("Windows", installer, layout.root, None, 4242)
    assert proc.terminated
    assert window.destroyed


def test_failed_update_download_says_so_and_keeps_the_window(tmp_path):
    def broken(url, dest, report):
        raise OSError("mất mạng")

    session, window, layout = make_session(tmp_path, FakePopen(), start_thread=Deferred())
    session.updater = make_updater(layout, download=broken)
    session.check_updates()
    session.install_update()
    update = window.last_state()["update"]
    assert update["state"] == "error" and "mất mạng" in update["message"]
    assert not window.destroyed


def test_setup_page_has_the_update_button():
    html = main_mod.setup_page({"steps": [], "current": None, "progress": None, "message": "", "error": None, "update": None})
    assert "Cập nhật và khởi động lại" in html and "pywebview.api.update()" in html


def test_closing_stops_a_running_step_command(tmp_path):
    import sys

    from desktop import steps as steps_mod

    done = threading.Event()
    result = []

    def run():
        result.append(steps_mod.run_streaming(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            cwd=str(tmp_path), env=None, creationflags=0, on_line=lambda line: None,
        ))
        done.set()

    threading.Thread(target=run, daemon=True).start()
    for _ in range(50):
        if steps_mod._RUNNING:
            break
        threading.Event().wait(0.1)
    steps_mod.kill_running()
    assert done.wait(10)
    assert result[0] != 0


def test_choose_folder_returns_the_picked_folder(tmp_path):
    class Window:
        def create_file_dialog(self, kind, directory=""):
            self.asked = (kind, directory)
            return (str(tmp_path / "Video Thái"),)

    api = main_mod.JsApi()
    session, _, _ = make_session(tmp_path, FakePopen(), start_thread=Deferred())
    session.window = Window()
    api._session = session
    assert api.choose_folder(str(tmp_path)) == str(tmp_path / "Video Thái")
    session.window.create_file_dialog = lambda kind, directory="": None  # cancelled
    assert api.choose_folder("") is None
