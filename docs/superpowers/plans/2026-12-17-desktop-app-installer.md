# Desktop App, Installer and Self-Update Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the studio as an installed desktop app (Windows setup, Mac M2 dmg) that opens in its own window, keeps everything under one root folder, and updates itself from GitHub releases with one click.

**Architecture:** A small launcher (`desktop/`, built with PyInstaller, window by pywebview) owns the root folder: it copies the app code it carries into `<root>/app`, brings up uv/Python/libraries/FFmpeg/Chromium/models with a progress page, then runs the existing FastAPI server from `<root>/runtime/venv` and points its window at it. The backend learns its data root from an environment variable and gains update and old-folder endpoints; the React UI gets an update banner and two Settings sections. CI builds an Inno Setup installer and a dmg, self-tests both, and publishes one release.

**Tech Stack:** Python 3.12, pywebview 5, PyInstaller, Inno Setup 6, hdiutil, FastAPI, React/Vite, GitHub Actions (windows-latest, macos-14).

**Spec:** `docs/superpowers/specs/2026-12-17-desktop-app-installer-design.md`

## Global Constraints

- Only the owner uses it: Windows PC (RTX 3060 Ti) and a Mac M2. No Intel Mac, no Linux build.
- Window title "Douyin → Thai Studio". No console window, no browser tab.
- Windows installer `DouyinThaiSubtitles-Setup.exe`: per-user (no admin), folder choice, default `%LOCALAPPDATA%\Programs\DouyinThaiSubtitles`, Start menu + Desktop shortcuts, uninstaller. Target ≤ 200 MB.
- Mac `DouyinThaiSubtitles-mac.dmg` (Apple Silicon); root `~/Library/Application Support/DouyinThaiSubtitles`.
- Root layout: `app/ runtime/ cache/ models/ browser/ ffmpeg/ data/ logs/`. Nothing else written outside the root (and the `.app` on Mac).
- Env vars set before anything runs: `UV_PYTHON_INSTALL_DIR`, `UV_CACHE_DIR`, `UV_PROJECT_ENVIRONMENT`, `HF_HOME`, `MODELSCOPE_CACHE`, `TORCH_HOME`, `PLAYWRIGHT_BROWSERS_PATH`, `PATH` (ffmpeg first).
- Update check on start and every 6 hours against `DevonReyesDavidJR/Auto-Transcript` latest release; banner text "Có bản mới vX.Y.Z", button "Cập nhật"; Settings shows the version and "Kiểm tra cập nhật". Never interrupts a running job.
- First-run errors offer "Thử lại" and "Mở thư mục log".
- Old Windows data at `%LOCALAPPDATA%\DouyinThaiSubtitles\data` is copied in when `<root>/data` has no database; nothing is deleted without the owner clicking "Xoá".
- FFmpeg must have `h264_nvenc` on Windows, `h264_videotoolbox` on the Mac.
- Dependencies exactly from `uv.lock` (incl. the Windows `onnxruntime-directml` swap and its repair).
- UI copy is Vietnamese, sentence case.

## Review Focus

1. The owner picks a folder with spaces or Vietnamese letters (`D:\Phần mềm\Douyin Thai`): every step, the server and the update installer must still work.
2. The network drops halfway through the 3 GB library download: the next "Thử lại" resumes from the uv cache and does not start over or leave a half-written venv that blocks later runs.
3. An update is clicked while a Series export runs: the download proceeds, install waits until no job is queued or running, the banner says it is waiting.
4. GitHub answers 403 (rate limit) or the network is off: the app starts normally, no banner, Settings says it could not check.
5. Migrated videos keep playing and re-exporting after the owner clicks "Xoá" on the old folder: the database's stored paths point into the new root.

---

## File Structure

| File | Responsibility |
|---|---|
| `backend/config.py` | `AppPaths` gains a separate data root |
| `backend/updates.py` (new) | version, GitHub latest release, download, platform install command |
| `backend/legacy.py` (new) | old scattered folders: list with sizes, delete one |
| `backend/warmup.py` (new) | download ASR models and load OCR once, printing progress lines |
| `backend/api/app.py` | data root from env; `/api/update*`, `/api/legacy-locations*` |
| `backend/db.py` | `has_active_jobs()`, `move_paths(old, new)` |
| `backend/providers/douyin/cookie_provider.py` | Chromium lookup honours `PLAYWRIGHT_BROWSERS_PATH` |
| `frontend/src/components/UpdateBanner.tsx` (new), `App.tsx`, `pages/SettingsPage.tsx`, `api.ts` | banner and Settings sections |
| `desktop/layout.py` (new) | root folder per OS, the env dict |
| `desktop/steps.py` (new) | first-run steps: payload, uv, libraries, FFmpeg, Chromium, models, old data |
| `desktop/main.py` (new) | window, progress page, server process, single instance, `--self-test` |
| `desktop/setup_page.html` (new) | first-run progress page |
| `packaging/icon.png` (new), `packaging/build_payload.py` (new), `packaging/windows/installer.iss` (new), `packaging/mac/make_dmg.sh` (new) | packaging |
| `.github/workflows/release.yml` (replaces `release-windows.yml`, `smoke-windows.yml`) | version → build+self-test Windows & Mac → publish |
| removed: `packaging/win_launcher.py`, `packaging/win_smoke.py` | old one-file launcher |

---

### Task 1: Separate code root and data root in the backend

**Files:**
- Modify: `backend/config.py`, `backend/api/app.py`, `backend/providers/douyin/cookie_provider.py`
- Test: `tests/test_desktop_backend.py` (new)

**Interfaces:**
- Produces: `AppPaths(root: Path, data_root: Path | None = None)`; `data_dir == (data_root or root) / "data"`. `create_app(root_dir=None, data_root=None)`; when `data_root` is None it reads env `DOUYIN_THAI_DATA_ROOT`. UI is still served from `root/frontend/dist`. `create_app` stores `paths` on `app.state.paths`.

- [ ] **Step 1: Write the failing tests**

```python
def test_data_lives_under_the_data_root(tmp_path):
    paths = AppPaths(tmp_path / "app", data_root=tmp_path)
    assert paths.db_path == tmp_path / "data" / "app.db"
    assert AppPaths(tmp_path).data_dir == tmp_path / "data"

def test_create_app_reads_the_data_root_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DOUYIN_THAI_DATA_ROOT", str(tmp_path / "root"))
    app = create_app(root_dir=tmp_path / "code")
    assert (tmp_path / "root" / "data" / "app.db").is_file()
    assert app.state.paths.root == tmp_path / "code"

def test_chromium_lookup_defers_to_playwright_browsers_path(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    assert _find_playwright_chromium() is None
```

- [ ] **Step 2:** Run `.venv/bin/python -m pytest -q tests/test_desktop_backend.py` — Expected: FAIL (`data_root` unexpected keyword).
- [ ] **Step 3:** Implement as in Interfaces. `_find_playwright_chromium` returns None when `PLAYWRIGHT_BROWSERS_PATH` is set (Playwright then resolves it).
- [ ] **Step 4:** Run the test file, then the full suite. Expected: PASS; full suite shows only the 3 known failures (lifespan, settings roundtrip, Thai title).
- [ ] **Step 5:** Commit `Backend: data root separate from code root`.

### Task 2: Update service and API

**Files:**
- Create: `backend/updates.py`
- Modify: `backend/db.py`, `backend/api/app.py`
- Test: `tests/test_updates.py` (new)

**Interfaces:**
- Consumes: `app.state.paths` (Task 1).
- Produces:
  - `REPO = "DevonReyesDavidJR/Auto-Transcript"`; asset names `WINDOWS_ASSET = "DouyinThaiSubtitles-Setup.exe"`, `MAC_ASSET = "DouyinThaiSubtitles-mac.dmg"`.
  - `current_version(code_root: Path) -> str` (reads `code_root/VERSION`, stripped; `"dev"` if missing).
  - `is_newer(latest: str, current: str) -> bool` (compares `vX.Y.Z` numerically; `"dev"` is never updated).
  - `class Updater(code_root, root: Path | None, system: str, get=httpx.get, stream=httpx.stream, has_jobs=lambda: False, spawn=subprocess.Popen, exit=os._exit)` with `status(refresh=False) -> dict`, `start() -> None` (background thread: download → wait for no jobs → install), and state field `state` in `idle | downloading | waiting | installing | error`.
  - `status()` dict: `{current, latest, newer, notes, can_install, state, progress, message}`. GitHub answers cached 6 hours; `refresh=True` bypasses. Any GitHub/network error → `newer: False`, `message: "Không kiểm tra được bản mới: <reason>"`.
  - `can_install` is true only when `root` is set (env `DOUYIN_THAI_ROOT`) and the release has this OS's asset.
  - `install_command(system, installer: Path, root: Path, app_bundle: Path | None, pid: int) -> list[str]`:
    - Windows: `[installer, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", f"/DIR={root}"]`.
    - Darwin: `["/bin/bash", <script path>]` where the script (written next to the dmg) waits for `pid` to exit, `hdiutil attach -nobrowse -mountpoint <tmp>`, `rm -rf <app_bundle>`, `ditto <tmp>/DouyinThaiSubtitles.app <app_bundle>`, `hdiutil detach`, `xattr -dr com.apple.quarantine <app_bundle>`, `open <app_bundle>`. Paths quoted with `shlex.quote`.
  - After spawning, the server exits with code **75** (the launcher reads 75 as "closing for update").
  - Download goes to `<root>/cache/updates/<asset>`; `progress` is 0..1.
  - `Database.has_active_jobs() -> bool` (any job `queued` or `running`).
  - API: `GET /api/update?refresh=0|1` → `status()`; `POST /api/update` → `start()`, 409 with message when `can_install` is false.
  - App bundle path from env `DOUYIN_THAI_APP_BUNDLE` (Mac).
  - The lifespan calls `status()` once at start and then every 6 hours, so the cache is warm.

- [ ] **Step 1: Write the failing tests** (fake `get`/`stream`/`spawn`/`exit`):
  - `test_newer_release_is_reported_with_notes`: release `v1.3.0`, VERSION `v1.2.9` → `newer` True, `notes` = release body, `can_install` True on Windows with root.
  - `test_github_error_is_quiet`: `get` raises `httpx.ConnectError` → `newer` False, message starts with "Không kiểm tra được bản mới".
  - `test_dev_build_never_updates`: no VERSION → `current == "dev"`, `newer` False.
  - `test_answer_is_cached_for_six_hours`: two `status()` calls → one `get` call; `refresh=True` → two.
  - `test_install_waits_for_running_jobs`: `has_jobs` True for the first 2 polls → state passes through `waiting`, then `spawn` gets the Windows command and `exit(75)` is called.
  - `test_windows_command_survives_spaces_and_vietnamese`: root `D:\Phần mềm\Douyin Thai` → `/DIR=D:\Phần mềm\Douyin Thai` is one argument.
  - `test_mac_script_quotes_paths`: app bundle `/Applications/Douyin Thai.app` → script contains `'/Applications/Douyin Thai.app'` and `xattr -dr com.apple.quarantine`.
  - `test_post_update_without_root_is_refused`: API → 409.
- [ ] **Step 2:** Run `pytest -q tests/test_updates.py` — Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `backend/updates.py`, `has_active_jobs`, the endpoints and lifespan loop as specified. The poll interval while waiting for jobs is 10 s (injectable for tests).
- [ ] **Step 4:** Run the file and full suite. Expected: PASS (+3 known failures).
- [ ] **Step 5:** Commit `Backend: check, download and install updates`.

### Task 3: Old folders list and removal

**Files:**
- Create: `backend/legacy.py`
- Modify: `backend/api/app.py`, `backend/db.py`
- Test: `tests/test_legacy.py` (new)

**Interfaces:**
- Produces:
  - `legacy_locations(env: Mapping[str, str], home: Path, root: Path) -> list[dict]`: each `{key, label, path, size_bytes}`, only those that exist and are not inside `root`. Keys and labels:
    - `old_app` → "Bản cũ của app (đã chép dữ liệu sang bản mới)" at `%LOCALAPPDATA%\DouyinThaiSubtitles`;
    - `uv_python` → "Python cũ" at `%APPDATA%\uv\python`;
    - `uv_cache` → "Bộ nhớ đệm tải thư viện cũ" at `%LOCALAPPDATA%\uv\cache`;
    - `playwright` → "Chromium cũ" at `%LOCALAPPDATA%\ms-playwright`;
    - `modelscope` → "Mô hình AI cũ (ModelScope)" at `~/.cache/modelscope`;
    - `huggingface` → "Mô hình AI cũ (Hugging Face, có thể app khác cũng dùng)" at `~/.cache/huggingface`.
  - `remove_location(key, env, home, root) -> None` (`shutil.rmtree`; unknown key → `KeyError`).
  - API, only when env `DOUYIN_THAI_ROOT` is set: `GET /api/legacy-locations` → list; `DELETE /api/legacy-locations/{key}` → 204, unknown → 404.
  - `Database.move_paths(old_prefix: str, new_prefix: str) -> int` rewrites `raw_path`, `no_vocals_path`, `preview_frame_path`, `output_path` in `videos` that start with `old_prefix`; returns rows changed.
- [ ] **Step 1: Write the failing tests**:
  - `test_lists_only_existing_folders_with_sizes`: create `uv_cache` with a 1 000-byte file → listed with `size_bytes == 1000`; missing ones not listed.
  - `test_never_lists_the_new_root`: `%LOCALAPPDATA%\DouyinThaiSubtitles` equal to root → not listed.
  - `test_remove_deletes_only_that_folder`.
  - `test_move_paths_rewrites_stored_video_paths`: video with `raw_path=<old>/data/raw/1.mp4` → `<new>/data/raw/1.mp4`; returns 1.
- [ ] **Step 2:** Run `pytest -q tests/test_legacy.py` — Expected: FAIL.
- [ ] **Step 3:** Implement. Sizes are computed with `os.scandir` recursion, ignoring unreadable entries.
- [ ] **Step 4:** Run the file and full suite — Expected: PASS (+3 known).
- [ ] **Step 5:** Commit `Backend: list and remove old scattered folders`.

### Task 4: Model warm-up command

**Files:**
- Create: `backend/warmup.py`
- Test: `tests/test_warmup.py` (new)

**Interfaces:**
- Consumes: `backend.providers.ai.asr._funasr_model_dir(alias) -> tuple[str, str]`, `backend.pipeline.screen_text._engine()`.
- Produces: `python -m backend.warmup` prints lines `PROGRESS <0..1> <Vietnamese message>` for: `paraformer-zh`, `fsmn-vad`, `ct-punc`, then "Đang nạp bộ đọc chữ (OCR)"; exit code 0, or 1 with `ERROR <message>` on the last line.
- [ ] **Step 1:** Test `test_warmup_reports_each_model_then_ocr` with both functions monkeypatched; assert the four PROGRESS lines in order with fractions 0.25, 0.5, 0.75, 1.0; and `test_warmup_reports_a_failed_download` → last line starts with `ERROR`, return code 1.
- [ ] **Step 2:** Run — Expected: FAIL.
- [ ] **Step 3:** Implement `main(argv=None, out=sys.stdout) -> int`.
- [ ] **Step 4:** Run — Expected: PASS.
- [ ] **Step 5:** Commit `Backend: warm-up command for first run`.

### Task 5: Update banner and Settings sections in the UI

**Files:**
- Create: `frontend/src/components/UpdateBanner.tsx`
- Modify: `frontend/src/api.ts`, `frontend/src/App.tsx`, `frontend/src/pages/SettingsPage.tsx`, `frontend/dist/**` (rebuilt)

**Interfaces:**
- Consumes: the Task 2 and Task 3 endpoints.
- Produces:
  - `api.getUpdate(refresh?: boolean): Promise<UpdateStatus>`, `api.startUpdate()`, `api.listLegacy(): Promise<LegacyLocation[]>`, `api.removeLegacy(key)`.
  - Banner (under the header, only when `newer`): "Có bản mới {latest}", a "Xem thay đổi" toggle showing `notes`, and the button "Cập nhật".
  - Button states:
    - `downloading` → "Đang tải bản mới… {n}%";
    - `waiting` → "Sẽ cập nhật khi việc đang chạy xong";
    - `installing` → "Đang cài, app sẽ tự mở lại".
  - When `can_install` is false, no button; the banner instead says "Tải bản mới trên trang GitHub", linking to the release page.
  - The banner polls `getUpdate()` on load, every 30 min, and every 2 s while the state is `downloading | waiting | installing`.
  - Settings, section "Phiên bản": "Đang dùng {current}", button "Kiểm tra cập nhật" (calls `getUpdate(true)`) and the result line ("Đã là bản mới nhất" / "Có bản mới {latest}" / the error message).
  - Settings, section "Thư mục cũ" (only when the list is non-empty): each row shows label, path, size in GB with one decimal, and a "Xoá" button that confirms with "Xoá {label}? Không hoàn tác được." and then refreshes the list.
- [ ] **Step 1:** Implement; `cd frontend && npm run build` — Expected: no type errors.
- [ ] **Step 2:** Verify in Chromium (Playwright) against a local server with `/api/update` stubbed to `newer: true` and `state: waiting`: banner text and waiting text visible, no console errors; Settings shows both sections. Screenshot for the record.
- [ ] **Step 3:** Commit `UI: update banner, version and old folders in Settings` including `frontend/dist`.

### Task 6: Launcher layout and first-run steps

**Files:**
- Create: `desktop/__init__.py`, `desktop/layout.py`, `desktop/steps.py`
- Test: `tests/test_desktop_steps.py` (new)

**Interfaces:**
- Consumes: payload produced by `packaging/build_payload.py` (Task 8):
  - `payload/app/` — `backend`, `frontend/dist`, `pyproject.toml`, `uv.lock`, `VERSION`;
  - `payload/uv/` — the uv binary.
- Produces:
  - `Layout(root: Path)` with properties `app, runtime, uv, venv, python_dir, cache, models, browser, ffmpeg, data, logs` (all under root; `uv` = `runtime/uv/uv[.exe]`, `venv` = `runtime/venv`, `python_dir` = `runtime/python`).
  - `venv_python` → `runtime/venv/Scripts/python.exe` on Windows, `runtime/venv/bin/python` elsewhere.
  - `default_root(system: str, executable: Path, home: Path) -> Path`: Windows → `executable.parent.parent` (exe lives in `<root>\launcher\`); Darwin → `home / "Library/Application Support/DouyinThaiSubtitles"`.
  - `child_env(layout, base: Mapping[str, str]) -> dict[str, str]`: the Global Constraints variables plus `UV_PYTHON_PREFERENCE=only-managed`, `DOUYIN_THAI_ROOT`, `DOUYIN_THAI_DATA_ROOT` (both = root), `PYTHONUTF8=1`.
    - `HF_HOME` = `models/huggingface`, `MODELSCOPE_CACHE` = `models/modelscope`, `TORCH_HOME` = `models/torch`.
  - `Step(key: str, label: str, done: Callable[[Layout], bool], run: Callable[[Layout, Report], None])`, `Report = Callable[[float | None, str], None]`.
  - `steps(system, payload: Path, run_cmd=subprocess.run, download=..., old_data: Path | None) -> list[Step]`. Steps, in order:
    1. `payload`: copy `payload/app` → `layout.app` when VERSION differs (replace the folder, keep nothing old); copy uv when missing or different size.
    2. `libraries`: `uv sync --frozen` in `layout.app` with `child_env`; on Windows then the onnxruntime check and `uv sync --frozen --reinstall-package onnxruntime-directml` repair. `done` when the venv python exists and a marker `runtime/synced-<VERSION>` exists.
    3. `ffmpeg`: Windows `https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n7.1-latest-win64-gpl-7.1.zip` (take `bin/ffmpeg.exe`, `bin/ffprobe.exe`); Darwin `https://ffmpeg.martin-riedl.de/redirect/latest/macos/arm64/release/ffmpeg.zip` and `.../ffprobe.zip` (chmod 755). If the download fails and `shutil.which("ffmpeg")` exists, done with message "Dùng FFmpeg có sẵn trên máy"; otherwise raise.
    4. `chromium`: `<venv_python> -m playwright install chromium`.
    5. `models`: `<venv_python> -m backend.warmup`, reporting its PROGRESS lines.
    6. `old_data` (Windows only, when `old_data` exists and `layout.data/app.db` doesn't): copytree, then `Database(layout.data / "app.db").move_paths(str(old_data), str(layout.data))` via `<venv_python> -c` — so the launcher never imports backend code.
  - Every subprocess gets `child_env`, `cwd=layout.app`, and on Windows `creationflags=CREATE_NO_WINDOW`. Output is appended to `logs/launcher.log`; the last non-empty line becomes the report message.
- [ ] **Step 1: Write the failing tests** (fake `run_cmd`/`download`, `tmp_path` roots):
  - `test_env_points_every_tool_inside_the_root`: every path value in `child_env` starts with the root; `PATH` starts with `ffmpeg`.
  - `test_root_with_spaces_and_vietnamese_reaches_subprocesses_intact`: root `tmp_path / "Phần mềm" / "Douyin Thai"` → the `uv sync` call gets `cwd` equal to `app` and an env whose `UV_PROJECT_ENVIRONMENT` is the exact path.
  - `test_payload_is_replaced_only_when_version_changes`.
  - `test_libraries_step_repairs_onnxruntime_on_windows`: the check returns code 1 → the reinstall command is run.
  - `test_failed_sync_is_not_marked_done`: `uv sync` fails → the step raises; `done()` stays False, so "Thử lại" runs it again.
  - `test_ffmpeg_falls_back_to_the_one_on_the_machine`.
  - `test_old_data_is_copied_once_and_paths_moved`: the move command gets the old and new data paths; a second run is skipped because `app.db` exists.
  - `test_default_root_per_os`.
- [ ] **Step 2:** Run `pytest -q tests/test_desktop_steps.py` — Expected: FAIL.
- [ ] **Step 3:** Implement `desktop/layout.py` and `desktop/steps.py` (stdlib only; `download(url, dest, report)` uses `urllib.request` with progress from `Content-Length`).
- [ ] **Step 4:** Run — Expected: PASS.
- [ ] **Step 5:** Commit `Launcher: one-folder layout and first-run steps`.

### Task 7: Launcher window, server process, self-test

**Files:**
- Create: `desktop/main.py`, `desktop/setup_page.html`
- Test: `tests/test_desktop_main.py` (new)

**Interfaces:**
- Consumes: Task 6 `Layout`, `default_root`, `child_env`, `steps`.
- Produces:
  - `free_port() -> int`.
  - `start_server(layout, port, popen=subprocess.Popen) -> Popen`: `<venv_python> -m uvicorn backend.api.app:app --host 127.0.0.1 --port <port>`, cwd `layout.app`, env `child_env`, stdout/stderr to `logs/server.log`, no console window.
  - `wait_ready(port, timeout=120) -> bool` (GET `/api/settings`).
  - `class Session(layout, steps, window_api)`: `run_steps()` drives the progress page through `window.evaluate_js("render(<json>)")`, where the json is `{steps:[{key,label,state}], current, progress, message, error}`; `retry()`; `open_logs()`.
  - `on_server_exit(code) -> str`: 75 → `"update"` (destroy the window, exit 0); any other code while the window is open → show the error page with "Thử lại" (restart the server) and "Mở thư mục log".
  - Single instance: `<root>/launcher.lock` holding the port. If the lock exists and that port answers, show "Douyin → Thai Studio đang mở ở một cửa sổ khác." (Windows `MessageBoxW`, Mac `osascript -e 'display dialog …'`) and exit.
  - Closing the window terminates the server (terminate, wait 10 s, kill) and removes the lock.
  - Window: `webview.create_window("Douyin → Thai Studio", html=setup_page, width=1360, height=880, min_size=(1100, 700))`. After the steps and `wait_ready`, `window.load_url(f"http://127.0.0.1:{port}")`. `DOUYIN_THAI_APP_BUNDLE` is set for the server on Mac (`.app` path from `sys.executable`).
  - `main(argv)`: `--self-test` runs `payload`, `libraries` and `ffmpeg` headless (no window), starts the server, checks `/api/settings` and that `ffmpeg -encoders` lists the OS's hardware encoder, prints `SELF-TEST OK`, exit 0; otherwise prints the failing step and exits 1. `--root <path>` overrides the root (CI).
  - `setup_page.html`:
    - one column: app name; the step list with ✓ / spinner / pending markers; a progress bar for the current step with its message; on error, the message plus the buttons "Thử lại" and "Mở thư mục log".
    - Vietnamese copy; labels "Chuẩn bị ứng dụng", "Python và thư viện AI (~3 GB, lần đầu)", "FFmpeg", "Trình duyệt cho Douyin", "Mô hình AI", "Chép dữ liệu bản cũ".
- [ ] **Step 1: Write the failing tests** (no pywebview import at module level; fakes for popen/window):
  - `test_exit_code_75_closes_for_update`.
  - `test_crash_shows_error_with_retry`: `render` json has `error` and the retry restarts the server.
  - `test_second_launch_reports_the_open_app`: lock with a listening port → message shown, no window.
  - `test_stale_lock_is_ignored`: lock with a dead port → proceeds.
  - `test_closing_the_window_stops_the_server`.
- [ ] **Step 2:** Run `pytest -q tests/test_desktop_main.py` — Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run, then a real self-test on Linux against a temp root, using the payload from Task 8 once it exists: `python -m desktop.main --self-test --root /tmp/...`. Expected: `SELF-TEST OK`; FFmpeg falls back to the system one here.
- [ ] **Step 5:** Commit `Launcher: window, server process, single instance, self-test`.

### Task 8: Packaging (payload, icon, PyInstaller, Inno Setup, dmg)

**Files:**
- Create: `packaging/build_payload.py`, `packaging/icon.png` (1024×1024), `packaging/windows/installer.iss`, `packaging/mac/make_dmg.sh`
- Delete: `packaging/win_launcher.py`, `packaging/win_smoke.py`
- Test: `tests/test_packaging.py` (new)

**Interfaces:**
- Produces:
  - `python packaging/build_payload.py --version vX.Y.Z --uv <path-to-uv-binary> --out build/payload` → `build/payload/app/{backend, frontend/dist, pyproject.toml, uv.lock, VERSION}` and `build/payload/uv/uv[.exe]`. No `__pycache__`, no `data/`.
  - PyInstaller (onedir, `--windowed`, `--name DouyinThaiSubtitles`, `--icon packaging/icon.png`, `--add-data build/payload:payload`, entry `desktop/main.py`); the launcher finds the payload at `Path(sys._MEIPASS) / "payload"`. On Mac, `--osx-bundle-identifier vn.douyinthai.studio`.
  - `installer.iss`:
    - `AppName=Douyin → Thai Studio`, fixed `AppId`, `PrivilegesRequired=lowest`, `DefaultDirName={localappdata}\Programs\DouyinThaiSubtitles`, `DisableDirPage=no`, `UsePreviousAppDir=yes`, `CloseApplications=force`, `OutputBaseFilename=DouyinThaiSubtitles-Setup`, `SetupIconFile`.
    - The PyInstaller folder goes to `{app}\launcher`. Desktop and Start menu shortcuts point to `{app}\launcher\DouyinThaiSubtitles.exe`.
    - `[Run]`: launch after interactive install (`postinstall skipifsilent`), and also after a silent install (`Check: WizardSilent`, `nowait`).
    - WebView2: if registry key `HKCU/HKLM\SOFTWARE\(WOW6432Node\)Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}` has no `pv`, run the bundled `MicrosoftEdgeWebview2Setup.exe /silent /install`.
    - `[UninstallDelete]` removes `app, runtime, cache, models, browser, ffmpeg, logs, launcher.lock`. The `[Code]` uninstall step asks "Xoá luôn video và dữ liệu của app?" and deletes `data` only on Yes.
  - `make_dmg.sh <app> <out.dmg>`: staging folder with the app and an `/Applications` symlink, `hdiutil create -volname "Douyin Thai Studio" -format UDZO`.
- [ ] **Step 1:** Test `test_payload_has_app_code_and_version_and_no_data`: run `build_payload.main` with a fake uv file into `tmp_path` and assert the layout, `VERSION` content, and absence of `data` and `__pycache__`.
- [ ] **Step 2:** Run — Expected: FAIL. Implement. Run — Expected: PASS.
- [ ] **Step 3:** Draw `icon.png` with Pillow (amber `#F5A524` rounded square, dark clapperboard glyph) via a one-off script; commit only the PNG.
- [ ] **Step 4:** Commit `Packaging: payload, icon, Inno Setup script, dmg script`.

### Task 9: Release workflow

**Files:**
- Create: `.github/workflows/release.yml`
- Delete: `.github/workflows/release-windows.yml`, `.github/workflows/smoke-windows.yml`

**Interfaces:**
- Consumes: Tasks 6–8.
- Produces: on push to `feature/douyin-series-v2` (paths-ignore `docs/**`), tags `v*`, and `workflow_dispatch`. Jobs:
  - `version` (ubuntu): the same patch-bump rule as today → output `tag`.
  - `windows` (windows-latest):
    1. Run the backend tests as today (`uv run pytest -q tests/test_api.py tests/test_schedule.py tests/test_series.py tests/test_finder.py tests/test_screen_text.py tests/test_desktop_steps.py tests/test_desktop_main.py tests/test_updates.py`).
    2. Download uv (`uv-x86_64-pc-windows-msvc.zip` from astral-sh/uv latest release) and the WebView2 bootstrapper (`https://go.microsoft.com/fwlink/p/?LinkId=2124703`).
    3. Build the payload, then PyInstaller with `pywebview`.
    4. Self-test: `dist\DouyinThaiSubtitles\DouyinThaiSubtitles.exe --self-test --root $env:RUNNER_TEMP\dts`. Must print `SELF-TEST OK`. (`h264_nvenc` is listed by `-encoders` even without a GPU.)
    5. `choco install innosetup`, `iscc packaging\windows\installer.iss`, upload `DouyinThaiSubtitles-Setup.exe` as an artifact.
  - `mac` (macos-14): same with `uv-aarch64-apple-darwin.tar.gz`; self-test checks `h264_videotoolbox`; `make_dmg.sh` → upload `DouyinThaiSubtitles-mac.dmg`.
  - `publish` (ubuntu, needs windows+mac, only on push): download both artifacts; `softprops/action-gh-release@v2` with `tag_name`, both files, and a body in Vietnamese:
    - Windows: download Setup, open it; if "Windows đã bảo vệ máy tính của bạn" appears, click "Thông tin thêm" → "Vẫn chạy".
    - Mac: open the dmg, drag to Applications; the first time, right-click the app → "Mở" → "Mở" (or System Settings → Quyền riêng tư & Bảo mật → "Vẫn mở").
    - Later versions update from inside the app.
- [ ] **Step 1:** Write the workflow. Check YAML with `python -c "import yaml,sys; yaml.safe_load(open('.github/workflows/release.yml'))"` — Expected: no error.
- [ ] **Step 2:** Commit `CI: build, self-test and publish Windows and Mac installers`.
- [ ] **Step 3 (after merge, owner already approved):** make the repository public (`gh api -X PATCH repos/DevonReyesDavidJR/Auto-Transcript -F private=false`; if this session is refused, ask the owner to do it in GitHub → Settings → Danger Zone → Change visibility). Then confirm the release assets appear and `GET https://api.github.com/repos/DevonReyesDavidJR/Auto-Transcript/releases/latest` answers without a token.
