"""Check GitHub for a newer release, download it and hand over to its installer.

Kept free of FastAPI so the launcher and tests can use it directly.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import subprocess
import threading
import time
from typing import Any, Callable

import httpx


REPO = "DevonReyesDavidJR/Auto-Transcript"
WINDOWS_ASSET = "DouyinThaiSubtitles-Setup.exe"
MAC_ASSET = "DouyinThaiSubtitles-mac.dmg"
MAC_APP_NAME = "DouyinThaiSubtitles.app"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
UPDATE_EXIT_CODE = 75
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CACHE_SECONDS = 6 * 3600
ERROR_CACHE_SECONDS = 15 * 60
_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "DouyinThaiStudio-updater"}
_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")

_STATE_MESSAGES = {
    "downloading": "Đang tải bản mới…",
    "waiting": "Đang chờ công việc đang chạy xong rồi mới cập nhật",
    "installing": "Đang cài bản mới, ứng dụng sẽ tự mở lại",
}


def current_version(code_root: Path) -> str:
    try:
        version = (Path(code_root) / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "dev"
    return version or "dev"


def _parse(version: str) -> tuple[int, int, int] | None:
    match = _VERSION_RE.match(version.strip())
    return tuple(int(part) for part in match.groups()) if match else None  # type: ignore[return-value]


def is_newer(latest: str, current: str) -> bool:
    if current == "dev":
        return False
    latest_parts, current_parts = _parse(latest), _parse(current)
    if latest_parts is None or current_parts is None:
        return False
    return latest_parts > current_parts


def asset_name(system: str) -> str | None:
    return {"Windows": WINDOWS_ASSET, "Darwin": MAC_ASSET}.get(system)


_MAC_SCRIPT_BODY = r"""
mkdir -p "$(dirname "$LOG")"
exec >>"$LOG" 2>&1
say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }
MOUNT=""
detach() {
  if [ -n "$MOUNT" ]; then
    hdiutil detach "$MOUNT" -force >/dev/null 2>&1
    rmdir "$MOUNT" 2>/dev/null
  fi
}
trap detach EXIT
fail() {
  say "FAILED: $*"
  rm -rf "$BUNDLE.new"
  if [ -d "$BUNDLE" ]; then
    say "Opening the old app again"
    open "$BUNDLE"
  fi
  exit 1
}

say "Update: waiting for the app (pid $PID) to close"
while kill -0 "$PID" 2>/dev/null; do sleep 1; done
# A run cut short between the two moves leaves the app only at .old: put it back first.
if [ ! -d "$BUNDLE" ] && [ -d "$BUNDLE.old" ]; then mv "$BUNDLE.old" "$BUNDLE"; fi
rm -rf "$BUNDLE.old" "$BUNDLE.new"

MOUNT="$(mktemp -d "${TMPDIR:-/tmp}/douyinthai-update.XXXXXX")" || fail "no temporary folder for the dmg"
say "Attaching $DMG at $MOUNT"
hdiutil attach -nobrowse -readonly -mountpoint "$MOUNT" "$DMG" || fail "hdiutil attach failed"
[ -d "$MOUNT/$APP_NAME" ] || fail "$APP_NAME is not in the dmg"
say "Copying the new app to $BUNDLE.new"
ditto "$MOUNT/$APP_NAME" "$BUNDLE.new" || fail "ditto failed"
xattr -dr com.apple.quarantine "$BUNDLE.new" || say "xattr failed (ignored)"
mv "$BUNDLE" "$BUNDLE.old" || fail "could not move the old app aside"
if ! mv "$BUNDLE.new" "$BUNDLE"; then
  mv "$BUNDLE.old" "$BUNDLE"
  fail "could not move the new app into place"
fi
rm -rf "$BUNDLE.old"
say "Installed; opening the new app"
open "$BUNDLE"
"""


def _mac_script(dmg: Path, root: Path, app_bundle: Path, pid: int) -> str:
    """Waits for the launcher `pid`, copies the app out of the dmg next to the old one, swaps the
    two only once the copy is whole, and always opens an app again. Logs to <root>/logs/update.log."""
    values = {
        "DMG": str(dmg),
        "BUNDLE": str(app_bundle),
        "APP_NAME": MAC_APP_NAME,
        "LOG": str(Path(root) / "logs" / "update.log"),
    }
    header = ["#!/bin/bash"] + [f"{key}={shlex.quote(value)}" for key, value in values.items()]
    header.append(f"PID={int(pid)}")
    return "\n".join(header) + "\n" + _MAC_SCRIPT_BODY.lstrip("\n")


def install_command(
    system: str, installer: Path, root: Path, app_bundle: Path | None, pid: int
) -> list[str]:
    if system == "Windows":
        return [
            str(installer),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/CLOSEAPPLICATIONS",
            f"/DIR={root}",
        ]
    if system == "Darwin":
        if app_bundle is None:
            raise ValueError("Không biết ứng dụng đang nằm ở đâu để thay bản mới")
        script = Path(installer).parent / "install-update.sh"
        script.write_text(_mac_script(Path(installer), Path(root), Path(app_bundle), pid), encoding="utf-8")
        return ["/bin/bash", str(script)]
    raise ValueError(f"Không hỗ trợ cập nhật trên {system}")


def _spawn_kwargs(system: str) -> dict[str, Any]:
    if system == "Windows":
        detached = 0x00000008  # DETACHED_PROCESS
        new_group = 0x00000200  # CREATE_NEW_PROCESS_GROUP
        return {"creationflags": detached | new_group, "close_fds": True}
    return {
        "start_new_session": True,
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }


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
        name = asset_name(self.system)
        if self._release is None or name is None:
            return None
        for asset in self._release.get("assets") or []:
            if asset.get("name") == name and asset.get("browser_download_url"):
                return str(asset["browser_download_url"])
        return None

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
        }

    # ----- installing -----

    def _set(self, state: str, progress: float | None = None, error: str = "") -> None:
        with self._lock:
            self.state = state
            if progress is not None:
                self.progress = progress
            self.error = error

    def start(self) -> None:
        with self._lock:
            if self.state in ("downloading", "waiting", "installing"):
                return
            self.state = "downloading"
            self.progress = 0.0
            self.error = ""
            self._thread = threading.Thread(target=self._run, name="app-update", daemon=True)
            self._thread.start()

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
        self._set("downloading", 1.0)

    def _run(self) -> None:
        try:
            self._check(refresh=False)
            url = self._asset_url()
            name = asset_name(self.system)
            if self.root is None or url is None or name is None:
                raise RuntimeError("Bản này không tự cập nhật được trên máy này")
            installer = self.root / "cache" / "updates" / name
            self._download(url, installer)
            while self._has_jobs():
                self._set("waiting")
                time.sleep(self.poll_interval)
            self._set("installing")
            pid = self._pid if self._pid is not None else os.getppid()
            command = install_command(self.system, installer, self.root, self.app_bundle, pid)
            kwargs = _spawn_kwargs(self.system)
            if self.system == "Windows":
                # The venv python.exe keeps the server in a kill-on-close job: leave it, or the
                # installer dies with the server. Not every job allows that, so fall back.
                try:
                    self._spawn(command, **{**kwargs, "creationflags": kwargs["creationflags"] | CREATE_BREAKAWAY_FROM_JOB})
                except OSError:
                    self._spawn(command, **kwargs)
            else:
                self._spawn(command, **kwargs)
        except Exception as exc:
            self._set("error", error=f"Cập nhật không thành công: {exc}")
            return
        self._exit(UPDATE_EXIT_CODE)
