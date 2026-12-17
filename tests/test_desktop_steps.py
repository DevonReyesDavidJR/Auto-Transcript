import os
import sys
import zipfile
import subprocess
from pathlib import Path

import pytest

from desktop import steps as steps_mod
from desktop.layout import Layout, child_env, default_root
from desktop.steps import steps


class FakeRun:
    """Records every command; `results` maps a command marker to (returncode, output lines)."""

    def __init__(self, results=None):
        self.calls = []
        self.results = results or {}

    def __call__(self, args, *, cwd, env, creationflags, on_line, **extra):
        self.calls.append({"args": [str(a) for a in args], "cwd": cwd, "env": env, "creationflags": creationflags, **extra})
        joined = " ".join(str(a) for a in args)
        code, lines = 0, []
        for marker, result in self.results.items():
            if marker in joined:
                code, lines = result
        for line in lines:
            on_line(line)
        return code

    def find(self, marker):
        return [c for c in self.calls if marker in " ".join(c["args"])]


def no_download(url, dest, report):
    raise AssertionError("no download expected")


def make_payload(tmp_path: Path, version: str, system: str = "Linux") -> Path:
    payload = tmp_path / "payload"
    app = payload / "app"
    (app / "backend").mkdir(parents=True, exist_ok=True)
    (app / "VERSION").write_text(version + "\n", encoding="utf-8")
    (app / "backend" / "code.py").write_text(f"# {version}\n", encoding="utf-8")
    (payload / "uv").mkdir(exist_ok=True)
    (payload / "uv" / ("uv.exe" if system == "Windows" else "uv")).write_bytes(b"uv-binary")
    return payload


def by_key(step_list):
    return {s.key: s for s in step_list}


def noop_report(fraction, message):
    pass


def test_env_points_every_tool_inside_the_root(tmp_path):
    layout = Layout(tmp_path / "root", system="Windows")
    env = child_env(layout, {"PATH": "C:\\Windows", "Path": "ignored-duplicate", "OTHER": "x"})
    root = str(layout.root)
    path_keys = [
        "UV_PYTHON_INSTALL_DIR", "UV_CACHE_DIR", "UV_PROJECT_ENVIRONMENT", "HF_HOME", "MODELSCOPE_CACHE",
        "TORCH_HOME", "PLAYWRIGHT_BROWSERS_PATH", "DOUYIN_THAI_ROOT", "DOUYIN_THAI_DATA_ROOT",
    ]
    for key in path_keys:
        assert env[key].startswith(root), key
    assert env["UV_PROJECT_ENVIRONMENT"] == str(layout.venv)
    assert env["HF_HOME"] == str(layout.models / "huggingface")
    assert env["MODELSCOPE_CACHE"] == str(layout.models / "modelscope")
    assert env["TORCH_HOME"] == str(layout.models / "torch")
    assert env["DOUYIN_THAI_ROOT"] == env["DOUYIN_THAI_DATA_ROOT"] == root
    assert env["UV_PYTHON_PREFERENCE"] == "only-managed"
    assert env["PYTHONUTF8"] == "1"
    assert env["PATH"].startswith(str(layout.ffmpeg))
    assert "C:\\Windows" in env["PATH"]
    assert [k for k in env if k.upper() == "PATH"] == ["PATH"]
    assert env["OTHER"] == "x"


def test_layout_folders_and_venv_python(tmp_path):
    win = Layout(tmp_path, system="Windows")
    mac = Layout(tmp_path, system="Darwin")
    assert win.venv_python == tmp_path / "runtime" / "venv" / "Scripts" / "python.exe"
    assert mac.venv_python == tmp_path / "runtime" / "venv" / "bin" / "python"
    assert win.uv == tmp_path / "runtime" / "uv" / "uv.exe"
    assert mac.uv == tmp_path / "runtime" / "uv" / "uv"
    assert mac.python_dir == tmp_path / "runtime" / "python"
    for name in ("app", "cache", "models", "browser", "ffmpeg", "data", "logs"):
        assert getattr(mac, name) == tmp_path / name


def test_root_with_spaces_and_vietnamese_reaches_subprocesses_intact(tmp_path):
    root = tmp_path / "Phần mềm" / "Douyin Thai"
    layout = Layout(root, system="Windows")
    run = FakeRun()
    libraries = by_key(steps("Windows", make_payload(tmp_path, "1.0.0", "Windows"), run_cmd=run, download=no_download))["libraries"]
    _ready_app(layout)
    libraries.run(layout, noop_report)
    sync = run.find("sync --frozen")[0]
    assert sync["args"][0] == str(layout.uv)
    assert sync["args"][sync["args"].index("--python") + 1] == "3.12.16"
    assert sync["cwd"] == str(layout.app)
    assert sync["env"]["UV_PROJECT_ENVIRONMENT"] == str(root / "runtime" / "venv")
    assert sync["creationflags"] == 0x08000000
    assert all(c["cwd"] == str(layout.app) for c in run.calls)


def test_payload_is_replaced_only_when_version_changes(tmp_path):
    layout = Layout(tmp_path / "root", system="Linux")
    payload = make_payload(tmp_path, "1.0.0")
    step = by_key(steps("Linux", payload, run_cmd=FakeRun(), download=no_download))["payload"]
    assert not step.done(layout)
    step.run(layout, noop_report)
    assert step.done(layout)
    assert (layout.app / "backend" / "code.py").read_text(encoding="utf-8") == "# 1.0.0\n"
    assert layout.uv.read_bytes() == b"uv-binary"

    # Same version: a file the user's app wrote is left alone.
    (layout.app / "local.txt").write_text("keep", encoding="utf-8")
    step.run(layout, noop_report)
    assert (layout.app / "local.txt").exists()

    # New version: the folder is replaced, nothing old kept.
    make_payload(tmp_path, "1.1.0")
    (payload / "uv" / "uv").write_bytes(b"uv-binary-newer")
    assert not step.done(layout)
    step.run(layout, noop_report)
    assert step.done(layout)
    assert not (layout.app / "local.txt").exists()
    assert (layout.app / "VERSION").read_text(encoding="utf-8").strip() == "1.1.0"
    assert (layout.app / "backend" / "code.py").read_text(encoding="utf-8") == "# 1.1.0\n"
    assert layout.uv.read_bytes() == b"uv-binary-newer"


def _ready_app(layout: Layout, version: str = "1.0.0") -> None:
    layout.app.mkdir(parents=True, exist_ok=True)
    (layout.app / "VERSION").write_text(version, encoding="utf-8")
    _installed_python(layout, "3.12.16")


def _installed_python(layout: Layout, version: str) -> Path:
    """What `uv python install` leaves: a real folder per patch version."""
    if layout.system == "Windows":
        exe = layout.python_dir / f"cpython-{version}-windows-x86_64-none" / "python.exe"
    else:
        exe = layout.python_dir / f"cpython-{version}-macos-aarch64-none" / "bin" / "python3"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"")
    return exe


def _make_venv_python(layout: Layout) -> None:
    layout.venv_python.parent.mkdir(parents=True, exist_ok=True)
    layout.venv_python.write_bytes(b"")


def test_libraries_step_repairs_onnxruntime_on_windows(tmp_path):
    layout = Layout(tmp_path / "root", system="Windows")
    _ready_app(layout)
    run = FakeRun({"import onnxruntime": (1, ["ImportError: DLL load failed"])})
    step = by_key(steps("Windows", tmp_path / "payload", run_cmd=run, download=no_download))["libraries"]
    step.run(layout, noop_report)
    check = run.find("import onnxruntime")[0]
    assert check["args"][0] == str(layout.venv_python)
    repair = run.find("--reinstall-package onnxruntime-directml")
    assert len(repair) == 1
    assert repair[0]["args"] == [str(layout.uv), "sync", "--frozen", "--no-dev",
        "--python", "3.12.16",
        "--reinstall-package", "onnxruntime-directml"]
    _make_venv_python(layout)
    assert step.done(layout)


def test_libraries_step_skips_the_repair_when_onnxruntime_loads(tmp_path):
    layout = Layout(tmp_path / "root", system="Windows")
    _ready_app(layout)
    run = FakeRun()
    by_key(steps("Windows", tmp_path / "payload", run_cmd=run, download=no_download))["libraries"].run(layout, noop_report)
    assert run.find("import onnxruntime")
    assert not run.find("--reinstall-package")


def test_libraries_step_has_no_onnxruntime_check_on_the_mac(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    run = FakeRun()
    by_key(steps("Darwin", tmp_path / "payload", run_cmd=run, download=no_download))["libraries"].run(layout, noop_report)
    assert [c["args"][1:] for c in run.calls] == [
        ["python", "install", "3.12"],
        ["sync", "--frozen", "--no-dev", "--python", "3.12.16"],
    ]
    assert run.calls[0]["creationflags"] == 0


def test_failed_sync_is_not_marked_done(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    _make_venv_python(layout)
    run = FakeRun({"sync --frozen": (2, ["Downloading torch", "error: Failed to fetch: connection reset", ""])})
    step = by_key(steps("Darwin", tmp_path / "payload", run_cmd=run, download=no_download))["libraries"]
    messages = []
    with pytest.raises(RuntimeError, match="connection reset"):
        step.run(layout, lambda fraction, message: messages.append(message))
    assert messages[-1] == "error: Failed to fetch: connection reset"
    assert not step.done(layout)
    log = (layout.logs / "launcher.log").read_text(encoding="utf-8")
    assert "Downloading torch" in log and "connection reset" in log

    run.results.clear()
    step.run(layout, noop_report)
    assert step.done(layout)
    # A new app version needs a new sync.
    _ready_app(layout, "1.1.0")
    assert not step.done(layout)


def _zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)


def test_ffmpeg_windows_takes_the_two_programs_from_the_zip(tmp_path):
    layout = Layout(tmp_path / "root", system="Windows")
    urls = []

    def download(url, dest, report):
        urls.append(url)
        _zip(dest, {
            "ffmpeg-n7.1-latest-win64-gpl-7.1/bin/ffmpeg.exe": b"ffmpeg",
            "ffmpeg-n7.1-latest-win64-gpl-7.1/bin/ffprobe.exe": b"ffprobe",
            "ffmpeg-n7.1-latest-win64-gpl-7.1/bin/ffplay.exe": b"ffplay",
        })

    step = by_key(steps("Windows", tmp_path / "payload", run_cmd=FakeRun(), download=download))["ffmpeg"]
    assert not step.done(layout)
    step.run(layout, noop_report)
    assert urls == ["https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n7.1-latest-win64-gpl-7.1.zip"]
    assert (layout.ffmpeg / "ffmpeg.exe").read_bytes() == b"ffmpeg"
    assert (layout.ffmpeg / "ffprobe.exe").read_bytes() == b"ffprobe"
    assert not (layout.ffmpeg / "ffplay.exe").exists()
    assert step.done(layout)


def test_ffmpeg_mac_downloads_both_programs(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    urls = []

    def download(url, dest, report):
        urls.append(url)
        name = "ffprobe" if "ffprobe" in url else "ffmpeg"
        _zip(dest, {name: name.encode()})

    step = by_key(steps("Darwin", tmp_path / "payload", run_cmd=FakeRun(), download=download))["ffmpeg"]
    step.run(layout, noop_report)
    assert urls == [
        "https://ffmpeg.martin-riedl.de/redirect/latest/macos/arm64/release/ffmpeg.zip",
        "https://ffmpeg.martin-riedl.de/redirect/latest/macos/arm64/release/ffprobe.zip",
    ]
    assert (layout.ffmpeg / "ffmpeg").read_bytes() == b"ffmpeg"
    assert (layout.ffmpeg / "ffprobe").read_bytes() == b"ffprobe"
    assert step.done(layout)


def test_ffmpeg_falls_back_to_the_one_on_the_machine(tmp_path, monkeypatch):
    layout = Layout(tmp_path / "root", system="Windows")

    def offline(url, dest, report):
        raise OSError("network is unreachable")

    step = by_key(steps("Windows", tmp_path / "payload", run_cmd=FakeRun(), download=offline))["ffmpeg"]
    monkeypatch.setattr(steps_mod.shutil, "which", lambda name: "C:\\ffmpeg\\bin\\ffmpeg.exe")
    messages = []
    step.run(layout, lambda fraction, message: messages.append(message))
    assert messages[-1] == "Dùng FFmpeg có sẵn trên máy"

    monkeypatch.setattr(steps_mod.shutil, "which", lambda name: None)
    with pytest.raises(OSError, match="unreachable"):
        step.run(layout, noop_report)
    assert not step.done(layout)


def test_chromium_installs_into_the_root(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    run = FakeRun()
    step = by_key(steps("Darwin", tmp_path / "payload", run_cmd=run, download=no_download))["chromium"]
    assert not step.done(layout)
    step.run(layout, noop_report)
    assert run.calls[0]["args"] == [str(layout.venv_python), "-m", "playwright", "install", "chromium"]
    assert run.calls[0]["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(layout.browser)
    assert step.done(layout)


def test_chromium_is_installed_again_after_an_update(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    (layout.browser / "chromium-1187").mkdir(parents=True)
    (layout.browser / "chromium-1187" / "INSTALLATION_COMPLETE").write_text("", encoding="utf-8")
    step = by_key(steps("Darwin", tmp_path / "payload", run_cmd=FakeRun(), download=no_download))["chromium"]
    assert not step.done(layout)
    step.run(layout, noop_report)
    assert step.done(layout)
    (layout.app / "VERSION").write_text("9.9.9", encoding="utf-8")
    assert not step.done(layout)


def test_models_step_reports_warmup_progress(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    run = FakeRun({"backend.warmup": (0, [
        "PROGRESS 0.25 Đang tải mô hình nhận giọng nói",
        "Downloading model.pt: 50%",
        "PROGRESS 1.0 Đang nạp bộ đọc chữ (OCR)",
    ])})
    step = by_key(steps("Darwin", tmp_path / "payload", run_cmd=run, download=no_download))["models"]
    assert not step.done(layout)
    reports = []
    step.run(layout, lambda fraction, message: reports.append((fraction, message)))
    assert run.calls[0]["args"] == [str(layout.venv_python), "-m", "backend.warmup"]
    assert (0.25, "Đang tải mô hình nhận giọng nói") in reports
    assert reports[-1] == (1.0, "Đang nạp bộ đọc chữ (OCR)")
    assert step.done(layout)


def test_models_step_raises_the_warmup_error(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    run = FakeRun({"backend.warmup": (1, ["PROGRESS 0.25 Đang tải mô hình nhận giọng nói", "ERROR no network"])})
    step = by_key(steps("Darwin", tmp_path / "payload", run_cmd=run, download=no_download))["models"]
    with pytest.raises(RuntimeError, match="^no network$"):
        step.run(layout, noop_report)
    assert not step.done(layout)


def test_steps_run_in_order():
    assert [s.key for s in steps("Darwin", Path("payload"))] == ["payload", "libraries", "ffmpeg", "chromium", "models"]


def test_default_run_cmd_streams_output_and_returns_the_exit_code(tmp_path):
    lines = []
    code = steps_mod.run_streaming(
        [sys.executable, "-c", "print('một'); print('hai'); raise SystemExit(3)"],
        cwd=str(tmp_path), env={**os.environ, "PYTHONUTF8": "1"}, creationflags=0, on_line=lines.append,
    )
    assert code == 3
    assert lines == ["một", "hai"]


def test_default_root_per_os(tmp_path):
    exe = tmp_path / "Phần mềm" / "DouyinThaiSubtitles" / "launcher" / "DouyinThaiSubtitles.exe"
    assert default_root("Windows", exe, tmp_path / "home") == tmp_path / "Phần mềm" / "DouyinThaiSubtitles"
    assert default_root("Darwin", Path("/Applications/X.app/Contents/MacOS/X"), tmp_path / "home") == (
        tmp_path / "home" / "Library" / "Application Support" / "DouyinThaiSubtitles"
    )


def test_download_names_itself_and_falls_back_to_curl(tmp_path, monkeypatch):
    import urllib.error

    import desktop.steps as steps_mod

    seen = {}

    def refuse(request, timeout):
        seen["ua"] = request.get_header("User-agent")
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    def fake_curl(args, **kwargs):
        seen["curl"] = args
        Path(args[args.index("-o") + 1]).write_bytes(b"zip")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(steps_mod.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(steps_mod.shutil, "which", lambda name: "/usr/bin/curl" if name == "curl" else None)
    monkeypatch.setattr(steps_mod.subprocess, "run", fake_curl)
    dest = tmp_path / "Phần mềm" / "ffmpeg.zip"
    steps_mod.download_file("https://example.test/ffmpeg.zip", dest, noop_report)
    assert seen["ua"] and "Python-urllib" not in seen["ua"]
    assert seen["curl"][0] == "/usr/bin/curl" and "https://example.test/ffmpeg.zip" in seen["curl"]
    assert dest.read_bytes() == b"zip"
    assert not dest.with_name("ffmpeg.zip.part").exists()


def test_venv_uses_the_real_python_folder_not_the_minor_version_link(tmp_path):
    # Windows refuses to follow uv's 3.12 junction for a normal user ("untrusted mount point", os error 448).
    layout = Layout(tmp_path / "root", system="Windows")
    _ready_app(layout)
    newest = _installed_python(layout, "3.12.18")
    _installed_python(layout, "3.12.9")
    link = layout.python_dir / "cpython-3.12-windows-x86_64-none"
    (link / "python.exe").parent.mkdir(parents=True)  # stands in for the junction
    (link / "python.exe").write_bytes(b"")
    # A venv made earlier through the link is thrown away; its packages come back from the uv cache.
    layout.venv.mkdir(parents=True)
    (layout.venv / "pyvenv.cfg").write_text(f"home = {link}\nversion_info = 3.12.16\n", encoding="utf-8")
    run = FakeRun()
    by_key(steps("Windows", tmp_path / "payload", run_cmd=run, download=no_download))["libraries"].run(layout, noop_report)
    sync = run.find("sync --frozen")[0]["args"]
    assert sync[sync.index("--python") + 1] == "3.12.18"
    assert newest.is_file()
    assert not (layout.venv / "pyvenv.cfg").exists()


def test_venv_made_from_the_real_folder_is_kept(tmp_path):
    layout = Layout(tmp_path / "root", system="Windows")
    _ready_app(layout)
    exe = layout.python_dir / "cpython-3.12.16-windows-x86_64-none" / "python.exe"
    layout.venv.mkdir(parents=True)
    (layout.venv / "pyvenv.cfg").write_text(f"home = {exe.parent}\n", encoding="utf-8")
    by_key(steps("Windows", tmp_path / "payload", run_cmd=FakeRun(), download=no_download))["libraries"].run(layout, noop_report)
    assert (layout.venv / "pyvenv.cfg").exists()


def test_env_keeps_uv_python_out_of_the_user_profile(tmp_path):
    env = child_env(Layout(tmp_path / "root", system="Windows"), {})
    assert env["UV_PYTHON_INSTALL_BIN"] == "0"
    assert env["UV_PYTHON_INSTALL_REGISTRY"] == "0"


def test_minor_version_link_is_removed_after_install(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    real = layout.python_dir / "cpython-3.12.16-macos-aarch64-none"
    link = layout.python_dir / "cpython-3.12-macos-aarch64-none"
    try:
        os.symlink(real, link, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    by_key(steps("Darwin", tmp_path / "payload", run_cmd=FakeRun(), download=no_download))["libraries"].run(layout, noop_report)
    assert not os.path.lexists(link)
    assert (real / "bin" / "python3").is_file()


def test_python_install_tripping_on_the_link_still_uses_the_installed_python(tmp_path):
    layout = Layout(tmp_path / "root", system="Windows")
    _ready_app(layout)
    run = FakeRun({"python install": (2, ["error: failed to query metadata of symlink (os error 448)"])})
    step = by_key(steps("Windows", tmp_path / "payload", run_cmd=run, download=no_download))["libraries"]
    step.run(layout, noop_report)
    assert run.find("sync --frozen")


def test_python_install_failing_with_no_python_is_an_error(tmp_path):
    layout = Layout(tmp_path / "root", system="Windows")
    layout.app.mkdir(parents=True)
    (layout.app / "VERSION").write_text("1.0.0", encoding="utf-8")
    run = FakeRun({"python install": (2, ["error: connection reset"])})
    step = by_key(steps("Windows", tmp_path / "payload", run_cmd=run, download=no_download))["libraries"]
    with pytest.raises(RuntimeError, match="connection reset"):
        step.run(layout, noop_report)
    assert not run.find("sync --frozen")


def test_models_step_shows_download_output_and_stops_a_silent_download(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    run = FakeRun({"backend.warmup": (0, [
        "PROGRESS 0.75 Đang tải mô hình đặt dấu câu",
        "model.pt:  45%|####5     | 500M/1.11G [01:10<01:25, 7.1MB/s]",
    ])})
    reports = []
    by_key(steps("Darwin", tmp_path / "payload", run_cmd=run, download=no_download))["models"].run(
        layout, lambda fraction, message: reports.append((fraction, message)))
    assert (0.75, "Đang tải mô hình đặt dấu câu: model.pt:  45%|####5     | 500M/1.11G [01:10<01:25, 7.1MB/s]") in reports
    assert run.calls[0]["idle_timeout"] == steps_mod.MODEL_IDLE_TIMEOUT


def test_stalled_model_download_says_so(tmp_path):
    layout = Layout(tmp_path / "root", system="Darwin")
    _ready_app(layout)
    run = FakeRun({"backend.warmup": (steps_mod.STALLED, ["PROGRESS 0.75 Đang tải mô hình đặt dấu câu"])})
    with pytest.raises(RuntimeError, match="đứng"):
        by_key(steps("Darwin", tmp_path / "payload", run_cmd=run, download=no_download))["models"].run(layout, noop_report)


def test_run_streaming_stops_a_command_that_goes_silent(tmp_path):
    import time

    lines = []
    started = time.monotonic()
    code = steps_mod.run_streaming(
        [sys.executable, "-c", "import time; print('hi', flush=True); time.sleep(60)"],
        cwd=str(tmp_path), env=dict(os.environ), creationflags=0, on_line=lines.append, idle_timeout=1,
    )
    assert code == steps_mod.STALLED
    assert lines[0] == "hi"
    assert time.monotonic() - started < 20


def test_env_uses_plain_http_for_hugging_face(tmp_path):
    assert child_env(Layout(tmp_path / "root", system="Windows"), {})["HF_HUB_DISABLE_XET"] == "1"
