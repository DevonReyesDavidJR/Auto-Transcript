"""Self-contained Windows .exe launcher for Douyin -> Thai Subtitle Studio."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

APP_DIR_NAME = "DouyinThaiSubtitles"
PORT = 8000
URL = f"http://127.0.0.1:{PORT}"


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def _install_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    root = Path(base) / APP_DIR_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root


def _refresh_windows_path() -> None:
    extra = [
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".cargo" / "bin"),
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links"),
    ]
    if os.name == "nt":
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + "
                    "[Environment]::GetEnvironmentVariable('Path','User')",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.stdout.strip():
                extra.append(proc.stdout.strip())
        except OSError:
            pass
    current = os.environ.get("PATH", "")
    os.environ["PATH"] = os.pathsep.join([*extra, current])


def _sync_bundled_app(src: Path, dst: Path) -> None:
    """Copy bundled app code & prebuilt UI to dst while preserving dst/data and dst/.venv."""
    for rel_dir in ("backend", "frontend/dist"):
        src_dir = src / rel_dir
        dst_dir = dst / rel_dir
        if src_dir.is_dir():
            if dst_dir.exists():
                shutil.rmtree(dst_dir)
            shutil.copytree(src_dir, dst_dir)
    for rel_file in ("pyproject.toml", "uv.lock"):
        src_file = src / rel_file
        if src_file.is_file():
            shutil.copy2(src_file, dst / rel_file)


def _ensure_uv() -> str:
    _refresh_windows_path()
    uv = shutil.which("uv")
    if uv:
        print("[1/4] Da co uv.")
        return uv

    print("[1/4] Dang cai dat uv (tu dong quan ly Python 3.12)...")
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "irm https://astral.sh/uv/install.ps1 | iex",
        ],
        check=True,
    )
    _refresh_windows_path()
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("Khong tim thay uv sau khi cai dat. Hay dong va mo lai file .exe.")
    return uv


def _ensure_ffmpeg() -> None:
    _refresh_windows_path()
    if shutil.which("ffmpeg"):
        print("[2/4] Da co FFmpeg.")
        return

    winget = shutil.which("winget")
    if winget:
        print("[2/4] Dang cai dat FFmpeg qua winget...")
        subprocess.run(
            [
                winget,
                "install",
                "-e",
                "--id",
                "Gyan.FFmpeg",
                "--accept-package-agreements",
                "--accept-source-agreements",
            ],
            check=False,
        )
        _refresh_windows_path()
    if not shutil.which("ffmpeg"):
        print("[CANH BAO] Chua tim thay FFmpeg trong PATH. Neu xuat video bi loi, hay mo lai file .exe.")
    else:
        print("[2/4] Da cai xong FFmpeg.")


def _open_browser_when_ready() -> None:
    while True:
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            break
        except OSError:
            time.sleep(0.5)
    webbrowser.open(URL)


def _repair_onnxruntime(uv: str, app_dir: Path) -> None:
    """onnxruntime and onnxruntime-directml install the same folder: removing the old one can take files of the new."""
    check = [uv, "run", "python", "-c", "import onnxruntime; onnxruntime.get_available_providers()"]
    if subprocess.run(check, cwd=str(app_dir), check=False, capture_output=True).returncode == 0:
        return
    print("      Dang cai lai thu vien OCR (onnxruntime-directml)...")
    subprocess.run([uv, "sync", "--reinstall-package", "onnxruntime-directml"], cwd=str(app_dir), check=True)


def main() -> int:
    print("==================================================")
    print("  Douyin -> Thai Subtitle Studio (Windows)")
    print("==================================================")
    print()

    try:
        src = _bundle_root()
        app_dir = _install_root()
        _sync_bundled_app(src, app_dir)

        uv = _ensure_uv()
        _ensure_ffmpeg()

        print("[3/4] Dang dong bo Python 3.12 & thu vien AI (FunASR, OpenCC, Whisper)...")
        subprocess.run([uv, "sync"], cwd=str(app_dir), check=True)
        _repair_onnxruntime(uv, app_dir)

        marker = app_dir / ".venv" / ".chromium_installed"
        if not marker.is_file():
            print("[4/4] Dang tai trinh duyet Chromium (chi tai 1 lan dau)...")
            res = subprocess.run(
                [uv, "run", "playwright", "install", "chromium"],
                cwd=str(app_dir),
                check=False,
            )
            if res.returncode == 0:
                marker.write_text("ok\n", encoding="utf-8")
        else:
            print("[4/4] Da co Chromium.")

        print()
        print(f"Dang khoi dong app tai {URL} ...")
        print(f"Thu muc du lieu & video xuat: {app_dir / 'data'}")
        print("(Giu cua so nay mo trong khi su dung app)")
        print()

        threading.Thread(target=_open_browser_when_ready, daemon=True).start()
        proc = subprocess.run(
            [
                uv,
                "run",
                "uvicorn",
                "backend.api.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(PORT),
            ],
            cwd=str(app_dir),
            check=False,
        )
        if proc.returncode:
            raise RuntimeError(f"App da dung (ma loi {proc.returncode}). Xem chi tiet loi o phia tren.")
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(f"\n[LOI] {exc}")
        input("\nNhan Enter de dong cua so...")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
