"""The launcher: one window, the first-run steps, the server process, one instance per root, `--self-test`.

    python -m desktop.main [--root <dir>] [--payload <dir>] [--self-test]

Stdlib only, except pywebview, which is imported where the window is made. Never imports `backend`.
"""

import argparse
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

if __package__ in (None, ""):  # run as a script (PyInstaller entry point): make `desktop` importable
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from desktop.layout import Layout, child_env, default_root
from desktop import update as updates
from desktop.steps import CREATE_NO_WINDOW, Step, download_file, kill_running, steps as first_run_steps

TITLE = "Douyin → Thai Studio"
ALREADY_OPEN = "Douyin → Thai Studio đang mở ở một cửa sổ khác."
LOCK_NAME = "launcher.lock"
LABELS = {
    "payload": "Chuẩn bị ứng dụng",
    "libraries": "Python và thư viện AI (~3 GB, lần đầu)",
    "ffmpeg": "FFmpeg",
    "chromium": "Trình duyệt cho Douyin",
    "models": "Mô hình AI",
}
HARDWARE_ENCODER = {"Windows": "h264_nvenc", "Darwin": "h264_videotoolbox"}
SELF_TEST_STEPS = ("payload", "libraries", "ffmpeg")
REPO = Path(__file__).resolve().parent.parent

Popen = Callable[..., Any]
StartThread = Callable[[Callable[[], None]], None]


def _thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True).start()


# --- server process ---------------------------------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def app_bundle(executable: Path) -> Path | None:
    """`.../X.app/Contents/MacOS/X` → `.../X.app`."""
    return next((p for p in executable.parents if p.suffix == ".app"), None)


def server_env(layout: Layout, environ: Mapping[str, str], executable: Path | None = None) -> dict[str, str]:
    """`child_env` without the frozen launcher's own variables; on Mac, where the `.app` is (for updates)."""
    base = {k: v for k, v in environ.items() if not k.startswith(("_PYI_", "_MEIPASS"))}
    if "LD_LIBRARY_PATH_ORIG" in base:  # PyInstaller on Linux
        base["LD_LIBRARY_PATH"] = base.pop("LD_LIBRARY_PATH_ORIG")
    env = child_env(layout, base)
    # An installer started by the server relaunches the app: it must start as a fresh PyInstaller process.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if layout.system == "Darwin":
        bundle = app_bundle(executable or Path(sys.executable))
        if bundle is not None:
            env["DOUYIN_THAI_APP_BUNDLE"] = str(bundle)
    return env


def start_server(layout: Layout, port: int, popen: Popen = subprocess.Popen, environ: Mapping[str, str] | None = None) -> Any:
    """`<venv_python> -m uvicorn ...`, a direct child of this process (the Mac updater waits for our pid)."""
    layout.logs.mkdir(parents=True, exist_ok=True)
    log = open(layout.logs / "server.log", "a", encoding="utf-8")
    try:
        log.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] start server on port {port}\n")
        log.flush()
        return popen(
            [str(layout.venv_python), "-m", "uvicorn", "backend.api.app:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(layout.app),
            env=server_env(layout, os.environ if environ is None else environ),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=CREATE_NO_WINDOW if layout.system == "Windows" else 0,
        )
    finally:
        log.close()  # the child has its own handle


def wait_ready(port: int, timeout: float = 120, proc: Any = None) -> bool:
    """Poll GET /api/settings until it answers 200; give up early if `proc` has exited."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            with opener.open(f"http://127.0.0.1:{port}/api/settings", timeout=5) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.5)
    return False


def stop_process(proc: Any) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


# --- setup page -------------------------------------------------------------------------------

def setup_page(state: dict[str, Any]) -> str:
    html = (Path(__file__).resolve().parent / "setup_page.html").read_text(encoding="utf-8")
    return html.replace("/*INITIAL_STATE*/null", json.dumps(state).replace("<", "\\u003c"))


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class LauncherUpdate:
    """Update from the setup page, before Python and the app's libraries exist (the server's banner
    takes over once the app is open). Same installer and command as the server's updater."""

    def __init__(
        self,
        layout: Layout,
        current: str,
        system: str,
        *,
        fetch: Callable[[], dict[str, Any]] = updates.latest_release,
        download: Callable[..., None] = download_file,
        spawn: Popen = subprocess.Popen,
        pid: int | None = None,
        bundle: Path | None = None,
    ):
        self.layout = layout
        self.current = current
        self.system = system
        self._fetch = fetch
        self._download = download
        self._spawn = spawn
        self._pid = pid
        self._bundle = bundle
        self._release: dict[str, Any] | None = None
        self.view: dict[str, Any] | None = None

    def check(self) -> None:
        try:
            release = self._fetch()
        except Exception as exc:  # offline, rate limit: the setup page just shows no offer
            _log(self.layout, f"update check failed: {exc!r}")
            return
        latest = str(release.get("tag_name") or "")
        if updates.is_newer(latest, self.current) and updates.asset_url(release, self.system):
            self._release = release
            self.view = {"latest": latest, "state": "available", "progress": None, "message": f"Có bản mới {latest}"}

    def install(self, report: Callable[[], None]) -> bool:
        """Download the installer and start it; True once it runs (the caller then closes the app)."""
        if self._release is None or self.view is None:
            return False
        latest = self.view["latest"]
        url = updates.asset_url(self._release, self.system)
        name = updates.asset_name(self.system)
        assert url is not None and name is not None
        installer = self.layout.root / "cache" / "updates" / name

        def progress(fraction: float | None, message: str) -> None:
            self.view = {"latest": latest, "state": "downloading", "progress": fraction, "message": f"Đang tải bản {latest}…"}
            report()

        try:
            progress(None, "")
            self._download(url, installer, progress)
            pid = self._pid if self._pid is not None else os.getpid()
            command = updates.install_command(self.system, installer, self.layout.root, self._bundle, pid)
            updates.spawn_installer(self._spawn, self.system, command)
        except Exception as exc:
            _log(self.layout, f"update failed: {exc!r}")
            self.view = {"latest": latest, "state": "error", "progress": None, "message": f"Cập nhật không thành công: {exc}"}
            report()
            return False
        self.view = {"latest": latest, "state": "installing", "progress": 1.0, "message": "Đang khởi động lại để cập nhật…"}
        report()
        return True


class Session:
    """Runs the steps on the setup page, then the server in the window; "Thử lại" runs it all again."""

    def __init__(
        self,
        layout: Layout,
        steps: list[Step],
        window_api: Any,
        *,
        port: int,
        popen: Popen = subprocess.Popen,
        ready: Callable[..., bool] = wait_ready,
        start_thread: StartThread = _thread,
        environ: Mapping[str, str] | None = None,
        open_logs: Callable[[Path], None] = open_folder,
    ):
        self.layout = layout
        self.steps = steps
        self.window = window_api
        self.port = port
        self._popen = popen
        self._ready = ready
        self._start_thread = start_thread
        self._environ = environ
        self._open_folder = open_logs
        self._busy = threading.Lock()
        self._proc: Any = None
        self._closing = False
        self._on_page = True
        self._states: dict[str, str] = {}
        self._current: str | None = None
        self._progress: float | None = None
        self._message = ""
        self._error: str | None = None
        self._last_render = 0.0
        self.updater: LauncherUpdate | None = None

    # The page ----------------------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        return {
            "steps": [{"key": s.key, "label": LABELS.get(s.key, s.label), "state": self._states.get(s.key, "pending")} for s in self.steps],
            "current": self._current,
            "progress": self._progress,
            "message": self._message,
            "error": self._error,
            "update": self.updater.view if self.updater is not None else None,
        }

    def render(self, force: bool = True) -> None:
        if self._closing:
            return
        now = time.monotonic()
        if not force and now - self._last_render < 0.1:
            return
        self._last_render = now
        state = self.state()
        if not self._on_page:
            self._on_page = True
            self.window.load_html(setup_page(state))
        self.window.evaluate_js(f"render({json.dumps(state)})")

    def _report(self, progress: float | None, message: str) -> None:
        self._progress, self._message = progress, message
        self.render(force=False)

    def _fail(self, message: str) -> None:
        self._error = message
        if self._current in self._states:
            self._states[self._current] = "error"
        self.render()

    # The flow ----------------------------------------------------------------------------
    def start(self, wait: bool = False) -> None:
        """Steps, then the server, then the app in the window. Runs off the GUI thread.
        Without `wait`, does nothing while another run is under way."""
        if not self._busy.acquire(blocking=wait):
            return
        try:
            if self.run_steps():
                self._serve()
        finally:
            self._busy.release()

    def run_steps(self) -> bool:
        self._error = None
        self._states = {s.key: "pending" for s in self.steps}
        for step in self.steps:
            if self._closing:
                return False
            self._current, self._progress, self._message = step.key, None, ""
            self._states[step.key] = "running"
            self.render()
            try:
                if step.key == "payload":
                    self.stop_server()  # the payload step replaces <root>/app
                if not step.done(self.layout):
                    step.run(self.layout, self._report)
            except Exception as exc:
                _log(self.layout, f"step {step.key} failed: {exc!r}")
                self._fail(str(exc) or type(exc).__name__)
                return False
            self._states[step.key] = "done"
        self._current, self._progress, self._message = "server", None, "Đang khởi động…"
        self.render()
        return True

    def _serve(self) -> None:
        self.stop_server()
        try:
            proc = start_server(self.layout, self.port, popen=self._popen, environ=self._environ)
        except OSError as exc:
            self._fail(f"Không chạy được máy chủ: {exc}")
            return
        self._proc = proc
        self._start_thread(lambda: self._watch(proc))
        if self._closing or self._proc is not proc:
            return
        if not self._ready(self.port, timeout=120, proc=proc):
            if self._proc is proc and proc.poll() is None:
                self._fail("Máy chủ không phản hồi. Xem logs/server.log.")
            return
        if self._proc is proc and not self._closing:
            self._on_page = False
            self.window.load_url(f"http://127.0.0.1:{self.port}")

    def _watch(self, proc: Any) -> None:
        code = proc.wait()
        if self._proc is proc:
            self._proc = None
            self.on_server_exit(code)

    def on_server_exit(self, code: int) -> str:
        _log(self.layout, f"server exited with code {code}")
        if self._closing:
            return "closed"
        if code == 75:  # backend.updates.UPDATE_EXIT_CODE: the installer is running and waits for us
            self._closing = True
            self.window.destroy()
            return "update"
        self._current = "server"
        self._fail(f"Máy chủ đã dừng (mã {code}). Xem logs/server.log.")
        return "error"

    def check_updates(self) -> None:
        if self.updater is not None:
            self.updater.check()
            if self.updater.view is not None and self._on_page:
                self.render()

    def install_update(self) -> None:
        if self.updater is None:
            return
        if self.updater.install(lambda: self.render() if self._on_page else None):
            # The Mac install script waits for this process; the Windows installer relaunches the app.
            self.close()
            self.window.destroy()

    def retry(self) -> None:
        self.stop_server()
        self.start(wait=True)  # a run that is just ending (its server crashed) must not swallow the click

    def open_logs(self) -> None:
        self._open_folder(self.layout.logs)

    def stop_server(self) -> None:
        proc, self._proc = self._proc, None
        stop_process(proc)

    def close(self) -> None:
        self._closing = True
        self.stop_server()
        kill_running()  # a download or uv sync in flight must not outlive the window


class JsApi:
    """What the setup page may call; work runs off the GUI thread."""

    def __init__(self) -> None:
        self._session: Session | None = None

    def retry(self) -> None:
        if self._session is not None:
            _thread(self._session.retry)

    def open_logs(self) -> None:
        if self._session is not None:
            self._session.open_logs()

    def update(self) -> None:
        if self._session is not None:
            _thread(self._session.install_update)

    def choose_folder(self, start: str = "") -> str | None:
        """The OS folder picker, for the app's Settings ("Chọn thư mục…"); None when cancelled."""
        if self._session is None:
            return None
        try:
            import webview

            kind = webview.FileDialog.FOLDER if hasattr(webview, "FileDialog") else webview.FOLDER_DIALOG
        except ImportError:  # tests
            kind = "folder"
        picked = self._session.window.create_file_dialog(kind, directory=start or "")
        if not picked:
            return None
        return str(picked[0] if isinstance(picked, (list, tuple)) else picked)


def _log(layout: Layout, text: str) -> None:
    try:
        layout.logs.mkdir(parents=True, exist_ok=True)
        with open(layout.logs / "launcher.log", "a", encoding="utf-8") as log:
            log.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError:
        pass


# --- single instance --------------------------------------------------------------------------

BEACON_GREETING = "DouyinThaiStudio launcher "


class Beacon:
    """A socket this launcher keeps open while it runs. The lock holds its port and a random
    token, and the socket greets every caller with that token: a second launch sees the open app
    during first-run steps too, while a crash leaves a stale lock that a port reused by another
    program cannot confirm."""

    def __init__(self, lock: Path) -> None:
        self.lock = lock
        self.token = secrets.token_hex(16)
        self._greeting = (BEACON_GREETING + self.token + "\n").encode("ascii")
        self._stop = threading.Event()
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen()
        self._sock.settimeout(0.2)
        lock.write_text(f"{self._sock.getsockname()[1]} {self.token}", encoding="utf-8")
        self._thread = threading.Thread(target=self._serve, name="launcher-beacon", daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with conn:
                try:
                    conn.sendall(self._greeting)
                except OSError:
                    pass

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self._sock.close()
        self.lock.unlink(missing_ok=True)


def beacon_answers(port: int, token: str) -> bool:
    expected = (BEACON_GREETING + token + "\n").encode("ascii")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as conn:
            received = b""
            while len(received) < len(expected) and not received.endswith(b"\n"):
                chunk = conn.recv(256)
                if not chunk:
                    break
                received += chunk
    except OSError:  # refused, timed out, reset
        return False
    return received == expected


def other_instance(layout: Layout) -> bool:
    try:
        port_text, token = (layout.root / LOCK_NAME).read_text(encoding="utf-8").split()
        port = int(port_text)
    except (OSError, ValueError):
        return False
    return 0 < port < 65536 and beacon_answers(port, token)


def show_message(text: str) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x40)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.run(
            ["osascript", "-e", f'display dialog "{text}" with title "{TITLE}" buttons {{"OK"}} default button 1'],
            check=False,
        )
    else:
        print(text, file=sys.stderr)


# --- window -----------------------------------------------------------------------------------

def pywebview_gui(html: str, js_api: JsApi, started: Callable[[Any], None], closed: Callable[[], None]) -> None:
    import webview

    window = webview.create_window(TITLE, html=html, js_api=js_api, width=1360, height=880, min_size=(1100, 700))
    window.events.closed += closed
    webview.start(started, (window,))


def run_app(layout: Layout, payload: Path, notify: Callable[[str], None], gui: Callable[..., None]) -> int:
    layout.root.mkdir(parents=True, exist_ok=True)
    if other_instance(layout):
        notify(ALREADY_OPEN)
        return 0
    beacon = Beacon(layout.root / LOCK_NAME)
    api = JsApi()
    session: list[Session] = []

    def started(window: Any) -> None:
        s = Session(layout, first_run_steps(layout.system, payload), window, port=free_port())
        s.updater = LauncherUpdate(
            layout, launcher_version(payload), layout.system,
            bundle=app_bundle(Path(sys.executable)) if layout.system == "Darwin" else None,
        )
        api._session = s
        session.append(s)
        _thread(s.check_updates)
        s.start()

    def closed() -> None:
        if session:
            session[0].close()

    try:
        steps_preview = first_run_steps(layout.system, payload)
        initial = {
            "steps": [{"key": s.key, "label": LABELS.get(s.key, s.label), "state": "pending"} for s in steps_preview],
            "current": None, "progress": None, "message": "", "error": None, "update": None,
        }
        gui(setup_page(initial), api, started, closed)
    finally:
        closed()
        beacon.close()
    return 0


# --- self-test --------------------------------------------------------------------------------

def self_test(layout: Layout, payload: Path) -> int:
    """Headless: payload, libraries, FFmpeg, then the server answers and FFmpeg has the hardware encoder."""
    layout.logs.mkdir(parents=True, exist_ok=True)
    with open(layout.logs / "self-test.log", "w", encoding="utf-8") as log:

        def say(text: str) -> None:
            log.write(text + "\n")
            log.flush()
            try:
                print(text, flush=True)
            except (UnicodeEncodeError, OSError):
                pass

        def fail(step: str, why: str) -> int:
            say(f"SELF-TEST FAILED at {step}: {why}")
            return 1

        say(f"Self-test {datetime.now():%Y-%m-%d %H:%M:%S} system={layout.system} root={layout.root} payload={payload}")
        try:
            setup_page({"steps": [], "current": None, "progress": None, "message": "", "error": None})
        except OSError as exc:  # not bundled
            return fail("setup page", str(exc))
        last: list[str] = [""]

        def report(progress: float | None, message: str) -> None:
            if message != last[0]:
                last[0] = message
                say(f"  {message}")

        for step in first_run_steps(layout.system, payload):
            if step.key not in SELF_TEST_STEPS:
                continue
            say(f"[{step.key}] {step.label}")
            try:
                if not step.done(layout):  # FFmpeg may fall back to the one on PATH: checked below
                    step.run(layout, report)
            except Exception as exc:
                return fail(step.key, f"{type(exc).__name__}: {exc}")

        port = free_port()
        say(f"[server] port {port}")
        try:
            proc = start_server(layout, port)
        except OSError as exc:
            return fail("server", str(exc))
        try:
            if not wait_ready(port, timeout=300, proc=proc):
                say(_tail(layout.logs / "server.log"))
                return fail("server", f"/api/settings did not answer (exit code {proc.poll()})")
            say("  /api/settings answered")

            local = layout.ffmpeg / ("ffmpeg.exe" if layout.system == "Windows" else "ffmpeg")
            ffmpeg = str(local) if local.is_file() else shutil.which("ffmpeg")
            say(f"[encoder] {ffmpeg}")
            if ffmpeg is None:
                return fail("encoder", "no ffmpeg")
            encoders = subprocess.run(
                [ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW if layout.system == "Windows" else 0, timeout=60,
            )
            if encoders.returncode != 0:
                return fail("encoder", f"ffmpeg -encoders exited {encoders.returncode}")
            wanted = HARDWARE_ENCODER.get(layout.system)
            if wanted is None:
                say(f"  no hardware encoder required on {layout.system}")
            elif wanted not in encoders.stdout:
                return fail("encoder", f"{wanted} not in ffmpeg -encoders")
            else:
                say(f"  {wanted} found")
        finally:
            stop_process(proc)
        say("SELF-TEST OK")
        return 0


def _tail(path: Path, lines: int = 40) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return f"(no {path.name})"


# --- entry point ------------------------------------------------------------------------------

def launcher_version(payload: Path) -> str:
    try:
        return (payload / "app" / "VERSION").read_text(encoding="utf-8").strip() or "dev"
    except OSError:
        return "dev"


def payload_dir(explicit: Path | None) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "payload"  # type: ignore[attr-defined]
    return explicit if explicit is not None else REPO / "build" / "payload"


def main(
    argv: list[str] | None = None,
    *,
    notify: Callable[[str], None] = show_message,
    gui: Callable[..., None] = pywebview_gui,
) -> int:
    parser = argparse.ArgumentParser(prog="DouyinThaiSubtitles")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--payload", type=Path)
    args = parser.parse_args(argv)

    system = platform.system()
    root = args.root if args.root is not None else default_root(system, Path(sys.executable), Path.home())
    layout = Layout(root.resolve(), system=system)
    payload = payload_dir(args.payload)
    if args.self_test:
        return self_test(layout, payload)
    return run_app(layout, payload, notify, gui)


if __name__ == "__main__":
    sys.exit(main())
