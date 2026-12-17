# Desktop app, installer and self-update — design

## Why

Today the Windows build is a one-file `DouyinThaiSubtitles.exe` (`packaging/win_launcher.py`) that opens a
black console, installs uv, FFmpeg (winget), Python and the AI libraries over the network, then opens the
UI in the browser at `http://127.0.0.1:8000`. On the Mac the owner runs `start.command` from a checkout.
Libraries and models end up in about six places on the system drive:

| What | Where today |
|---|---|
| uv | `~/.local/bin` |
| Python 3.12 | `%APPDATA%\uv\python` |
| Download cache (GBs, duplicates the venv) | `%LOCALAPPDATA%\uv\cache` |
| App, venv, data | `%LOCALAPPDATA%\DouyinThaiSubtitles\{backend, .venv, data}` |
| ASR / translation models | `~/.cache/modelscope`, `~/.cache/huggingface` |
| Chromium | `%LOCALAPPDATA%\ms-playwright` |
| FFmpeg | winget's folder |

The owner wants one real app: installed from a setup file, opened from an icon, in its own window (not a
browser, no console), with everything it needs in one folder, and a one-click update whenever a new
version is released. **Only the owner uses it**: a Windows PC at home (RTX 3060 Ti) and a Mac M2 at
work.

This spec covers the app shell, installers, one-folder layout and self-update. The UI redesign is a
separate spec that comes after this one and runs inside this shell.

## Goals

1. **A real app window.** Opening the app shows a native window with the app's icon in the taskbar /
   Dock, titled "Douyin → Thai Studio". No console window, no browser tab, no address bar. Closing the
   window stops the app and its server.
2. **Installers.**
   - Windows: `DouyinThaiSubtitles-Setup.exe`. Per-user install (no admin prompt). The setup lets the
     owner pick the folder (default `%LOCALAPPDATA%\Programs\DouyinThaiSubtitles`), creates Start menu
     and Desktop shortcuts, and registers an uninstaller under Windows "Apps".
   - Mac: `DouyinThaiSubtitles-mac.dmg` for Apple Silicon (the owner's Mac is an M2). Drag the app to
     Applications.
   - Light installers (target ≤ 200 MB). Everything heavy is downloaded on first run.
3. **One folder.** Everything the app downloads or writes lives under one root:
   - Windows: the folder chosen in setup.
   - Mac: `~/Library/Application Support/DouyinThaiSubtitles` (the `.app` in Applications is replaced on
     every update, so nothing that must survive can live inside it).

   ```
   <root>/
     app/        backend code + built UI + VERSION  (replaced on every update)
     runtime/    uv binary, Python 3.12, the venv
     cache/      uv download cache (safe to delete)
     models/     ASR, OCR, translation models (HF_HOME, MODELSCOPE_CACHE, TORCH_HOME, …)
     browser/    Chromium for Douyin (PLAYWRIGHT_BROWSERS_PATH)
     ffmpeg/     ffmpeg + ffprobe
     data/       app.db, raw/, work/, outputs/  (the owner's videos)
     logs/       launcher and server logs
   ```

   The launcher sets every tool's location variable (uv: `UV_PYTHON_INSTALL_DIR`, `UV_CACHE_DIR`,
   `UV_PROJECT_ENVIRONMENT`; models: `HF_HOME`, `MODELSCOPE_CACHE`, `TORCH_HOME`;
   `PLAYWRIGHT_BROWSERS_PATH`; `PATH` gets `ffmpeg/` first) before it runs anything, so nothing lands
   elsewhere. The backend keeps using `AppPaths(root)`; its root becomes `<root>` so `data/` is
   `<root>/data`.
4. **First run window.** Inside the app window, a setup screen lists the steps (Python, libraries, AI
   models, Chromium, FFmpeg), shows what is downloading, a progress bar and the size where known. On
   failure it says which step failed, why, and offers "Thử lại" and "Mở thư mục log". Later launches skip
   finished steps; a launch after an update only syncs the libraries that changed.
5. **Self-update.**
   - On start and every 6 hours, the app asks GitHub for the latest release of
     `DevonReyesDavidJR/Auto-Transcript` (the repo becomes public; see Owner's decisions).
   - If it is newer than the running version, a banner shows "Có bản mới vX.Y.Z" with the release notes
     and a "Cập nhật" button. Settings shows the current version and a "Kiểm tra cập nhật" button.
   - "Cập nhật" downloads the right asset for this machine into `<root>/cache/updates` with progress,
     then installs it and reopens the app:
     - Windows: runs the new setup silently into the same folder, the app exits, setup relaunches it.
     - Mac: a small helper script waits for the app to quit, replaces the `.app` in Applications from the
       mounted `.dmg`, clears the quarantine flag, and reopens it.
   - Data, settings, models and downloaded libraries are kept.
   - While a job (prepare, export, Series run) is running, "Cập nhật" waits and says so; it never
     interrupts a job.
6. **Clearing the old install.** Owner's decision: nothing is carried over; the new app starts empty on
   both machines, and every folder the old app used is deleted (old app with its videos and data, uv's
   Python and cache, Chromium, the old AI models). Ollama and its models stay. Before anything is
   deleted, the app shows the list with sizes and the owner confirms once ("Xoá tất cả"); Settings also
   keeps a per-folder "Xoá". Nothing is deleted without the owner's click.
7. **Release.** Every merge into `feature/douyin-series-v2` keeps producing one release (patch bump, as
   now), now with two assets: the Windows setup and the Mac `.dmg`. The release page says how
   to get past the first-open warning on each OS (see Constraints). The version is written into
   `app/VERSION` at build time.

## Non-goals

- **Ollama and its models.** Ollama is a separate app the owner installs; its models stay where Ollama
  keeps them. Moving them would mean changing Ollama's own settings.
- Code signing and notarization (paid certificates).
- An offline installer that carries every library.
- Downloading only the changed files of the app code on update (the setup is small; libraries already
  update incrementally through uv).
- The UI redesign (next spec).
- Linux, and Intel Macs (torch 2.8 in `uv.lock` has no Intel Mac wheel).

## Anti-goals

- An update that loses videos, settings, models or a half-finished export.
- An app that can no longer start after an update and leaves the owner with no way back except
  reinstalling by hand. If the new version cannot start, the first-run screen must show the error and
  the log, and reinstalling the setup over it must work.
- Anything new written to the system drive outside the root (Windows) or outside the root and the `.app`
  (Mac), apart from what Windows and macOS themselves do for an installed app (shortcuts, uninstall
  entry).

## Constraints

- Unsigned apps: Windows SmartScreen shows "Windows protected your PC" (More info → Run anyway) once per
  setup file; macOS Gatekeeper refuses the first open (right-click → Open, or System Settings → Privacy &
  Security → Open Anyway). The release page explains both. A download made by the app itself (the
  update) does not carry the quarantine flag, so updates open without the warning.
- Windows window needs Microsoft Edge WebView2 (present on Windows 11 and updated Windows 10). Setup
  installs it if missing.
- Python 3.12 (`pyproject.toml`), dependencies from `uv.lock` exactly as today, including the Windows
  `onnxruntime-directml` swap and its repair step (`packaging/win_launcher.py:_repair_onnxruntime`).
- FFmpeg on Windows must include `h264_nvenc` (export uses it); on the Mac `h264_videotoolbox`.
- The release workflow keeps running the Windows backend tests before it builds.
- The UI and API stay as they are; only the shell around them changes.

## Approaches

1. **pywebview shell in Python** (chosen by the owner). The launcher is the same Python program, built
   with PyInstaller, that opens a native window through the OS web view (WebView2 / WebKit) and starts
   the FastAPI server. Inno Setup builds the Windows setup; `hdiutil` builds the `.dmg`. The updater is
   our own code. Fewest moving parts, one language, small installers.
2. Tauri shell with a Python sidecar: built-in updater and a more native feel, but adds Rust and a second
   build chain while Python still has to ship. Not much smaller.
3. Electron: about 150 MB heavier, and its built-in updater does not work on an unsigned Mac app, so we
   would write our own anyway.

## Owner's decisions

- Approach 1 (pywebview).
- Light installer, download on first run (only the owner installs, on two machines with good internet).
- Mac: Apple Silicon only (M2); no data to carry over from the Mac checkout.
- No data carried over on Windows either; old folders are deleted after one confirmation. Ollama stays.
- The repository becomes **public** so the app can read releases without a token. A scan of the whole
  history found no keys, cookies or passwords. Old commits carry an author address containing the
  owner's Mac host name; that becomes visible.

## Left to the builder

- Where FFmpeg comes from (a static build that meets the encoder constraint for each OS and chip; fall
  back to an FFmpeg already on the machine if the download fails).
- The server port (a free local port rather than a fixed 8000) and how a second launch behaves while the
  app is open (bring the window forward, or say the app is already open).
- How the update check talks to GitHub (unauthenticated REST, with caching to stay under its rate
  limit), and the exact wording of the banner beyond the strings above.
- Whether the first-run screen is a page served by the launcher or a page in the existing UI.
- The macOS runner for the Apple Silicon build.
- How the backend's code root (`<root>/app`, where `frontend/dist` is served from) is split from its data
  root (`<root>/data`); today both come from `AppPaths.root`.
