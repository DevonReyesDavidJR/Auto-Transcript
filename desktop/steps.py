"""First-run steps: each one knows whether it is done and how to do it, so "Thử lại" just runs the list again.

Stdlib only: the launcher is built on its own and never imports `backend`.
"""

import os
import queue
import shutil
import subprocess
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from desktop.layout import Layout, child_env

Report = Callable[[float | None, str], None]
Download = Callable[[str, Path, Report], None]
# run_cmd(args, cwd=, env=, creationflags=, on_line=) -> exit code; on_line gets each output line as it comes.
RunCmd = Callable[..., int]

CREATE_NO_WINDOW = 0x08000000
FFMPEG_WINDOWS = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n7.1-latest-win64-gpl-7.1.zip"
FFMPEG_MAC = "https://ffmpeg.martin-riedl.de/redirect/latest/macos/arm64/release/{name}.zip"


@dataclass(frozen=True)
class Step:
    key: str
    label: str
    done: Callable[[Layout], bool]
    run: Callable[[Layout, Report], None]


_RUNNING: set[subprocess.Popen] = set()  # step commands in flight, so closing the window can stop them


def kill_running() -> None:
    for proc in list(_RUNNING):
        try:
            proc.kill()
        except OSError:
            pass


STALLED = -2  # run_streaming's exit code when a command printed nothing for `idle_timeout` seconds
MODEL_IDLE_TIMEOUT = 600.0


def run_streaming(
    args: list[str], *, cwd: str, env: dict[str, str], creationflags: int, on_line: Callable[[str], None],
    idle_timeout: float | None = None,
) -> int:
    """Run a command, passing each line of its output (stdout and stderr) to `on_line`; return the exit code.

    With `idle_timeout`, a command that prints nothing for that long is killed and STALLED is returned.
    """
    with subprocess.Popen(
        args, cwd=cwd, env=env, creationflags=creationflags,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    ) as proc:
        _RUNNING.add(proc)
        try:
            return _pump(proc, on_line, idle_timeout)
        finally:
            _RUNNING.discard(proc)


def _pump(proc: subprocess.Popen, on_line: Callable[[str], None], idle_timeout: float | None) -> int:
    if True:
        assert proc.stdout is not None
        if idle_timeout is None:
            for line in proc.stdout:
                on_line(line.rstrip("\r\n"))
            return proc.wait()
        lines: queue.Queue[str | None] = queue.Queue()

        def pump() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        while True:
            try:
                line = lines.get(timeout=idle_timeout)
            except queue.Empty:
                proc.kill()
                proc.wait()
                on_line(f"Không có phản hồi trong {idle_timeout:.0f} giây, đã dừng.")
                return STALLED
            if line is None:
                return proc.wait()
            on_line(line.rstrip("\r\n"))


USER_AGENT = "DouyinThaiStudio/1 (+https://github.com/DevonReyesDavidJR/Auto-Transcript)"


def download_file(url: str, dest: Path, report: Report) -> None:
    """Download to `dest` (via `<dest>.part`), reporting progress from Content-Length.

    Some hosts refuse Python's downloader; then the system curl (macOS, Windows 10+) gets a try.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response, open(part, "wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            got = 0
            while chunk := response.read(1 << 20):
                out.write(chunk)
                got += len(chunk)
                message = f"Đang tải {dest.name}: {got / 1e6:.0f} MB"
                report(min(got / total, 1.0) if total else None, message + (f" / {total / 1e6:.0f} MB" if total else ""))
    except OSError:
        curl = shutil.which("curl")
        if not curl:
            raise
        report(None, f"Đang tải {dest.name}")
        flags = {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}
        result = subprocess.run(
            [curl, "-fsSL", "--retry", "2", "--connect-timeout", "30", "-o", str(part), url],
            capture_output=True, text=True, **flags,
        )
        if result.returncode != 0:
            part.unlink(missing_ok=True)
            raise
    os.replace(part, dest)


def _version(app: Path) -> str | None:
    try:
        return (app / "VERSION").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _append_log(layout: Layout, text: str) -> None:
    layout.logs.mkdir(parents=True, exist_ok=True)
    with open(layout.logs / "launcher.log", "a", encoding="utf-8") as log:
        log.write(text)


def steps(system: str, payload: Path, run_cmd: RunCmd = run_streaming, download: Download = download_file) -> list[Step]:
    windows = system == "Windows"
    flags = CREATE_NO_WINDOW if windows else 0
    payload_uv = payload / "uv" / ("uv.exe" if windows else "uv")
    exe = ".exe" if windows else ""

    def call(
        layout: Layout, args: list[str | Path], report: Report, on_line: Callable[[str], None] | None = None,
        idle_timeout: float | None = None,
    ) -> tuple[int, str]:
        """Run in `app` with the root's env, append output to logs/launcher.log; return (exit code, last line)."""
        layout.logs.mkdir(parents=True, exist_ok=True)
        last = ""
        with open(layout.logs / "launcher.log", "a", encoding="utf-8") as log:
            log.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] $ {' '.join(str(a) for a in args)}\n")

            def line(text: str) -> None:
                nonlocal last
                log.write(text + "\n")
                log.flush()
                if text.strip():
                    last = text.strip()
                    (on_line or (lambda t: report(None, t)))(last)

            code = run_cmd(
                [str(a) for a in args], cwd=str(layout.app), env=child_env(layout, os.environ),
                creationflags=flags, on_line=line,
                **({"idle_timeout": idle_timeout} if idle_timeout is not None else {}),
            )
            log.write(f"[exit {code}]\n")
        return code, last

    def check(layout: Layout, args: list[str | Path], report: Report, what: str) -> None:
        code, last = call(layout, args, report)
        if code != 0:
            raise RuntimeError(last or f"{what} thất bại (mã {code})")

    # 1. payload ------------------------------------------------------------------------------
    def payload_done(layout: Layout) -> bool:
        return (
            _version(layout.app) is not None
            and _version(layout.app) == _version(payload / "app")
            and layout.uv.is_file()
            and layout.uv.stat().st_size == payload_uv.stat().st_size
        )

    def payload_run(layout: Layout, report: Report) -> None:
        if _version(layout.app) is None or _version(layout.app) != _version(payload / "app"):
            report(None, "Đang chép mã ứng dụng")
            fresh = layout.app.with_name(layout.app.name + ".new")
            shutil.rmtree(fresh, ignore_errors=True)
            shutil.copytree(payload / "app", fresh)
            if layout.app.exists():
                shutil.rmtree(layout.app)
            fresh.rename(layout.app)
        if not layout.uv.is_file() or layout.uv.stat().st_size != payload_uv.stat().st_size:
            report(None, "Đang chép uv")
            layout.uv.parent.mkdir(parents=True, exist_ok=True)
            part = layout.uv.with_name(layout.uv.name + ".part")
            shutil.copy2(payload_uv, part)
            os.replace(part, layout.uv)

    # 2. libraries ----------------------------------------------------------------------------
    def synced_marker(layout: Layout) -> Path | None:
        version = _version(layout.app)
        return layout.runtime / f"synced-{version}" if version else None

    def libraries_done(layout: Layout) -> bool:
        marker = synced_marker(layout)
        return layout.venv_python.is_file() and marker is not None and marker.is_file()

    def real_python(layout: Layout) -> Path:
        """Newest installed 3.12 patch folder. uv also makes a `cpython-3.12-…` junction (symlink on the
        Mac); Windows refuses to follow a junction a normal user made ("untrusted mount point",
        os error 448), so the venv is built on the real folder instead."""
        found: list[tuple[tuple[int, ...], Path]] = []
        for folder in layout.python_dir.glob("cpython-3.12.*"):
            if folder.is_symlink() or os.path.isjunction(folder) or not folder.is_dir():
                continue
            patch = folder.name.split("-")[1]
            exe = folder / "python.exe" if windows else folder / "bin" / "python3"
            if exe.is_file() and all(part.isdigit() for part in patch.split(".")):
                found.append((tuple(int(part) for part in patch.split(".")), exe))
        if not found:
            raise RuntimeError(f"Không tìm thấy Python 3.12 trong {layout.python_dir}")
        return max(found)[1]

    def python_version(exe: Path) -> str:
        folder = exe.parent if windows else exe.parent.parent
        return folder.name.split("-")[1]

    def drop_minor_version_links(layout: Layout) -> None:
        for link in layout.python_dir.glob("cpython-3.12-*"):
            if link.is_symlink() or os.path.isjunction(link):
                try:
                    os.unlink(link)
                except OSError:
                    os.rmdir(link)  # a junction; rmdir removes the link, not its target

    def drop_venv_not_built_on(layout: Layout, python: Path) -> None:
        cfg = layout.venv / "pyvenv.cfg"
        if not cfg.is_file():
            return
        home = next((line.split("=", 1)[1].strip() for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines()
                     if line.split("=", 1)[0].strip() == "home"), "")
        real_home = python.parent
        if os.path.normcase(os.path.normpath(home)) not in {
            os.path.normcase(os.path.normpath(str(real_home))),
            os.path.normcase(os.path.normpath(str(real_home.parent))),
        }:
            report_line = f"Rebuilding venv: it was made from {home or 'an unknown Python'}\n"
            _append_log(layout, report_line)
            shutil.rmtree(layout.venv)

    def libraries_run(layout: Layout, report: Report) -> None:
        report(None, "Đang cài Python")
        drop_minor_version_links(layout)
        code, last = call(layout, [layout.uv, "python", "install", "3.12"], report)
        drop_minor_version_links(layout)
        try:
            python = real_python(layout)
        except RuntimeError:
            if code != 0:
                raise RuntimeError(last or f"uv python install thất bại (mã {code})") from None
            raise
        if code != 0:
            # Python itself is there; uv only tripped over its own minor-version link.
            _append_log(layout, f"uv python install exited {code} ({last}); using {python}\n")
        drop_venv_not_built_on(layout, python)
        # An exact patch version keeps uv from pointing the venv back at the minor-version link.
        version = python_version(python)
        report(None, "Đang cài thư viện")
        check(layout, [layout.uv, "sync", "--frozen", "--no-dev", "--python", version], report, "uv sync")
        if windows:
            # onnxruntime and onnxruntime-directml install the same folder: swapping one for the other can break it.
            probe = [layout.venv_python, "-c", "import onnxruntime; onnxruntime.get_available_providers()"]
            if call(layout, probe, report)[0] != 0:
                report(None, "Đang cài lại thư viện OCR (onnxruntime-directml)")
                check(layout, [layout.uv, "sync", "--frozen", "--no-dev", "--python", version, "--reinstall-package", "onnxruntime-directml"], report, "uv sync")
        for old in layout.runtime.glob("synced-*"):
            old.unlink()
        marker = synced_marker(layout)
        assert marker is not None
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("", encoding="utf-8")

    # 3. ffmpeg -------------------------------------------------------------------------------
    programs = [f"ffmpeg{exe}", f"ffprobe{exe}"]

    def ffmpeg_done(layout: Layout) -> bool:
        return all((layout.ffmpeg / p).is_file() for p in programs)

    def take(archive: Path, wanted: dict[str, Path]) -> None:
        """Extract the members whose file name (any folder) is in `wanted` to the given paths."""
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                name = info.filename.rsplit("/", 1)[-1]
                if name in wanted and not info.is_dir():
                    target = wanted.pop(name)
                    part = target.with_name(target.name + ".part")
                    with z.open(info) as src, open(part, "wb") as out:
                        shutil.copyfileobj(src, out)
                    if not windows:
                        part.chmod(0o755)
                    os.replace(part, target)
        if wanted:
            raise RuntimeError(f"Không thấy {', '.join(wanted)} trong {archive.name}")

    def ffmpeg_run(layout: Layout, report: Report) -> None:
        layout.ffmpeg.mkdir(parents=True, exist_ok=True)
        layout.cache.mkdir(parents=True, exist_ok=True)
        try:
            if windows:
                archive = layout.cache / "ffmpeg-win64.zip"
                download(FFMPEG_WINDOWS, archive, report)
                take(archive, {p: layout.ffmpeg / p for p in programs})
                archive.unlink(missing_ok=True)
            else:
                for program in programs:
                    archive = layout.cache / f"{program}-mac.zip"
                    download(FFMPEG_MAC.format(name=program), archive, report)
                    take(archive, {program: layout.ffmpeg / program})
                    archive.unlink(missing_ok=True)
        except Exception as exc:
            if shutil.which("ffmpeg"):
                _append_log(layout, f"FFmpeg download failed ({exc}); using the one on PATH\n")
                report(None, "Dùng FFmpeg có sẵn trên máy")
                return
            raise

    # 4. chromium -----------------------------------------------------------------------------
    # Playwright needs the exact browser revision its version pins, so the step is redone after
    # every app update; `playwright install` is quick when that revision is already there.
    def chromium_marker(layout: Layout) -> Path:
        return layout.browser / f"installed-{_version(layout.app)}"

    def chromium_done(layout: Layout) -> bool:
        return _version(layout.app) is not None and chromium_marker(layout).is_file()

    def chromium_run(layout: Layout, report: Report) -> None:
        report(None, "Đang tải Chromium")
        check(layout, [layout.venv_python, "-m", "playwright", "install", "chromium"], report, "Cài Chromium")
        layout.browser.mkdir(parents=True, exist_ok=True)
        for old in layout.browser.glob("installed-*"):
            old.unlink()
        chromium_marker(layout).write_text("", encoding="utf-8")

    # 5. models -------------------------------------------------------------------------------
    def warmed_marker(layout: Layout) -> Path:
        return layout.models / f"warmed-{_version(layout.app)}"

    def models_done(layout: Layout) -> bool:
        return _version(layout.app) is not None and warmed_marker(layout).is_file()

    def models_run(layout: Layout, report: Report) -> None:
        error: list[str] = []
        current: list = [None, "Đang tải mô hình"]  # fraction, message of the model being fetched

        def on_line(text: str) -> None:
            kind, _, rest = text.partition(" ")
            if kind == "PROGRESS":
                fraction, _, message = rest.partition(" ")
                try:
                    current[:] = [float(fraction), message]
                except ValueError:
                    return
                report(*current)
            elif kind == "ERROR":
                error.append(rest)
            else:
                # Download progress from Hugging Face / ModelScope, so a 1 GB model does not look frozen.
                report(current[0], f"{current[1]}: {text[:120]}")

        report(None, "Đang tải mô hình")
        code, last = call(layout, [layout.venv_python, "-m", "backend.warmup"], report, on_line, MODEL_IDLE_TIMEOUT)
        if code == STALLED:
            raise RuntimeError(
                f"{current[1]} bị đứng: {MODEL_IDLE_TIMEOUT / 60:.0f} phút không nhận thêm dữ liệu. "
                "Bấm Thử lại để tải tiếp phần còn thiếu."
            )
        if code != 0:
            raise RuntimeError(error[-1] if error else last or f"Tải mô hình thất bại (mã {code})")
        layout.models.mkdir(parents=True, exist_ok=True)
        for old in layout.models.glob("warmed-*"):
            old.unlink()
        warmed_marker(layout).write_text("", encoding="utf-8")

    return [
        Step("payload", "Chuẩn bị ứng dụng", payload_done, payload_run),
        Step("libraries", "Cài thư viện", libraries_done, libraries_run),
        Step("ffmpeg", "Tải FFmpeg", ffmpeg_done, ffmpeg_run),
        Step("chromium", "Tải trình duyệt Chromium", chromium_done, chromium_run),
        Step("models", "Tải mô hình AI", models_done, models_run),
    ]
