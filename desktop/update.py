"""Updates without third-party libraries: the launcher uses this before Python and the app's
libraries exist, and the server (`backend.updates`) uses the same code.

Which release is newest, which file to fetch, and the command that installs it.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import urllib.request
from pathlib import Path
from typing import Any, Callable

REPO = "DevonReyesDavidJR/Auto-Transcript"
WINDOWS_ASSET = "DouyinThaiSubtitles-Setup.exe"
MAC_ASSET = "DouyinThaiSubtitles-mac.dmg"
MAC_APP_NAME = "DouyinThaiSubtitles.app"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
UPDATE_EXIT_CODE = 75
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")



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


HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "DouyinThaiStudio-updater"}


def latest_release(timeout: float = 15) -> dict[str, Any]:
    """GitHub's latest release as a dict; raises on network, HTTP or format errors."""
    request = urllib.request.Request(LATEST_RELEASE_URL, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise ValueError("GitHub trả về dữ liệu lạ")
    return data


def asset_url(release: dict[str, Any] | None, system: str) -> str | None:
    name = asset_name(system)
    if release is None or name is None:
        return None
    for asset in release.get("assets") or []:
        if asset.get("name") == name and asset.get("browser_download_url"):
            return str(asset["browser_download_url"])
    return None


def spawn_installer(spawn: Callable[..., Any], system: str, command: list[str]) -> None:
    """Start the installer so it outlives this process (and, on Windows, the job it may sit in)."""
    kwargs = _spawn_kwargs(system)
    if system == "Windows":
        # The venv python.exe keeps the server in a kill-on-close job: leave it, or the
        # installer dies with the server. Not every job allows that, so fall back.
        try:
            spawn(command, **{**kwargs, "creationflags": kwargs["creationflags"] | CREATE_BREAKAWAY_FROM_JOB})
        except OSError:
            spawn(command, **kwargs)
    else:
        spawn(command, **kwargs)
