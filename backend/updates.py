"""Check GitHub for a newer release, download it on its own, and install it when asked.

The shared, library-free part (versions, assets, install command) lives in `desktop.update`.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, Callable

import httpx


from desktop.update import (  # noqa: F401  (re-exported: the API and tests use these names)
    CREATE_BREAKAWAY_FROM_JOB,
    LATEST_RELEASE_URL,
    MAC_APP_NAME,
    MAC_ASSET,
    REPO,
    UPDATE_EXIT_CODE,
    WINDOWS_ASSET,
    HEADERS as _HEADERS,
    _mac_script,
    _spawn_kwargs,
    asset_name,
    asset_url,
    install_command,
    is_newer,
    spawn_installer,
)

CACHE_SECONDS = 6 * 3600
ERROR_CACHE_SECONDS = 15 * 60

_STATE_MESSAGES = {
    "downloading": "Đang tải bản mới…",
    "ready": "Bản mới đã tải xong. Bấm Khởi động lại để cập nhật.",
    "waiting": "Sẽ khởi động lại để cập nhật khi việc đang chạy xong",
    "installing": "Đang khởi động lại để cập nhật…",
}


def current_version(code_root: Path) -> str:
    try:
        version = (Path(code_root) / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "dev"
    return version or "dev"


class Updater:
    """Checks, downloads and installs updates. On the Mac the install script waits for `pid`,
    which defaults to os.getppid(): the launcher that started this server."""

    def __init__(
        self,
        code_root: Path,
        root: Path | None,
        system: str,
        get: Callable[..., Any] = httpx.get,
        stream: Callable[..., Any] = httpx.stream,
        has_jobs: Callable[[], bool] = lambda: False,
        spawn: Callable[..., Any] = subprocess.Popen,
        exit: Callable[[int], Any] = os._exit,
        app_bundle: Path | None = None,
        poll_interval: float = 10.0,
        pid: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.code_root = Path(code_root)
        self.root = Path(root) if root is not None else None
        self.system = system
        self._get = get
        self._stream = stream
        self._has_jobs = has_jobs
        self._spawn = spawn
        self._exit = exit
        self.app_bundle = Path(app_bundle) if app_bundle is not None else None
        self.poll_interval = poll_interval
        self._pid = pid
        self._clock = clock
        self._lock = threading.Lock()
        self._check_lock = threading.Lock()
        self._release: dict[str, Any] | None = None
        self._check_error: str = ""
        self._checked_at: float | None = None
        self._thread: threading.Thread | None = None
        self._install_requested = False
        self._ready_tag: str | None = None
        self.state = "idle"
        self.progress = 0.0
        self.error = ""

    # ----- checking -----

    def _cache_fresh(self) -> bool:
        if self._checked_at is None:
            return False
        ttl = ERROR_CACHE_SECONDS if self._check_error else CACHE_SECONDS
        return self._clock() - self._checked_at < ttl

    def _check(self, refresh: bool) -> None:
        with self._check_lock:
            if not refresh and self._cache_fresh():
                return
            try:
                response = self._get(LATEST_RELEASE_URL, headers=_HEADERS, timeout=15, follow_redirects=True)
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict) or not data.get("tag_name"):
                    raise ValueError("GitHub trả về dữ liệu lạ")
                self._release = data
                self._check_error = ""
            except Exception as exc:  # network, HTTP status, bad JSON: never break the app
                self._release = None
                self._check_error = f"Không kiểm tra được bản mới: {exc}"
            self._checked_at = self._clock()

    def _asset_url(self) -> str | None:
        return asset_url(self._release, self.system)

    def status(self, refresh: bool = False) -> dict[str, Any]:
        self._check(refresh)
        current = current_version(self.code_root)
        latest = str(self._release.get("tag_name")) if self._release else None
        newer = bool(latest) and is_newer(latest, current)
        with self._lock:
            state, progress, error = self.state, self.progress, self.error
        if state == "error":
            message = error
        else:
            message = _STATE_MESSAGES.get(state, self._check_error)
        return {
            "current": current,
            "latest": latest,
            "newer": newer,
            "notes": (self._release.get("body") or "") if self._release else "",
            "can_install": self.root is not None and self._asset_url() is not None,
            "state": state,
            "progress": progress,
            "message": message,
            "install_requested": self._install_requested,
        }

    # ----- installing -----

    def _set(self, state: str, progress: float | None = None, error: str = "") -> None:
        with self._lock:
            self.state = state
            if progress is not None:
                self.progress = progress
            self.error = error

    def _latest_tag(self) -> str | None:
        return str(self._release.get("tag_name")) if self._release else None

    def _launch(self) -> None:
        self._thread = threading.Thread(target=self._run, name="app-update", daemon=True)
        self._thread.start()

    def prefetch(self) -> None:
        """Download a newer release in the background; it waits as "ready" until start()."""
        current = current_version(self.code_root)
        latest = self._latest_tag()
        if not latest or not is_newer(latest, current) or self.root is None or self._asset_url() is None:
            return
        with self._lock:
            if self.state in ("downloading", "waiting", "installing", "error"):
                return  # an error waits for the user's click instead of retrying every check
            if self.state == "ready" and self._ready_tag == latest:
                return
            self.state, self.progress, self.error = "downloading", 0.0, ""
            self._launch()

    def start(self) -> None:
        """Install and restart: right away if already downloaded, else once the download ends."""
        with self._lock:
            self._install_requested = True
            if self.state in ("downloading", "waiting", "installing"):
                return
            if self.state != "ready":
                self.state, self.progress = "downloading", 0.0
            self.error = ""
            self._launch()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _download(self, url: str, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        with self._stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30, read=120)) as response:
            response.raise_for_status()
            total = int(response.headers.get("content-length") or 0)
            done = 0
            with open(partial, "wb") as fh:
                for chunk in response.iter_bytes():
                    fh.write(chunk)
                    done += len(chunk)
                    if total:
                        self._set("downloading", min(done / total, 1.0))
        partial.replace(target)

    def _run(self) -> None:
        try:
            self._check(refresh=False)
            url = self._asset_url()
            name = asset_name(self.system)
            latest = self._latest_tag()
            if self.root is None or url is None or name is None:
                raise RuntimeError("Bản này không tự cập nhật được trên máy này")
            installer = self.root / "cache" / "updates" / name
            if not (self._ready_tag == latest and installer.is_file()):
                self._download(url, installer)
                self._ready_tag = latest
            with self._lock:
                if not self._install_requested:
                    self.state, self.progress = "ready", 1.0
                    return
                self.state, self.progress = "waiting" if self._has_jobs() else "installing", 1.0
            while self._has_jobs():
                self._set("waiting")
                time.sleep(self.poll_interval)
            self._set("installing")
            pid = self._pid if self._pid is not None else os.getppid()
            command = install_command(self.system, installer, self.root, self.app_bundle, pid)
            spawn_installer(self._spawn, self.system, command)
        except Exception as exc:
            with self._lock:
                self._install_requested = False
            self._set("error", error=f"Cập nhật không thành công: {exc}")
            return
        self._exit(UPDATE_EXIT_CODE)
