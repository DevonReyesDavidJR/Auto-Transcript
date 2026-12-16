# Design Document: Douyin-to-Thai YouTube Shorts Automation App

**Date:** 2026-12-16  
**Project Size:** Full Project  
**Status:** Approved

---

## 1. Intent & The Why

The user runs (or is building) a **Thai-language YouTube Shorts channel** sourced from viral Chinese Douyin content. Manually browsing Douyin, finding high-engagement videos, removing watermarks, transcribing Chinese speech, translating into natural Thai, dubbing without ruining the original sound effects, blurring hardcoded Chinese captions, and burning Thai subtitles is slow and repetitive.

This application automates the heavy lifting locally on the user's Mac while keeping a **human-in-the-loop review step** before publishing — so the user can pick the best high-like videos, quickly fix any awkward Thai translations or blur box placement, and export publish-ready 9:16 YouTube Shorts safely.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Curated Douyin Channel Monitoring:** Manage a list of fixed Douyin creator channels and a minimum like threshold. Scan channels to discover high-like videos and avoid duplicate entries.
2. **Watermark-Free Download:** Download selected Douyin videos in original 9:16 quality without the Douyin watermark.
3. **Chinese-to-Thai Transcription & Editable Translation:** Extract timestamped Chinese speech, translate it into Thai, and let the user review/edit each subtitle/dubbing line in the UI before final render.
4. **SFX-Preserving Thai Dubbing:** Strip the original Chinese voice while preserving original BGM and sound effects (SFX). Automatically duck (lower) the BGM/SFX volume **only during moments when Thai dubbed speech is playing**, keeping SFX crisp everywhere else.
5. **Chinese Text Blur + Thai Subtitles:** Blur the hardcoded Chinese subtitle region on the video (with visual preview/adjustment on the 9:16 frame) and burn clear, properly shaped Thai subtitles on top.
6. **Flexible Free & Paid AI Stack:** Work 100% free out of the box (local Whisper + free translation + Edge-TTS Thai voices), while letting the user plug in paid API keys (Gemini / OpenAI for natural colloquial Thai translation, ElevenLabs / OpenAI TTS for expressive Thai voices) in Settings.
7. **Pluggable Douyin Source Layer:** Default to free local cookie-based scraping, structured behind a clean provider interface so a third-party Douyin API (e.g., TikHub / RapidAPI) can be plugged in later without rewriting the app.

### Non-Goals (v1)
- **Auto-uploading to YouTube** (no YouTube Data API / Google OAuth flow in v1; user exports MP4 files and uploads manually).
- **Global keyword/trending search on Douyin** (v1 focuses on curated channel monitoring; a simple single-URL paste box is included only as a manual fallback).
- **Horizontal 16:9 multi-clip compilations** (v1 outputs 9:16 Shorts only).
- **Native macOS desktop packaging (Electron/Tauri)** or cloud/multi-user deployment.
- **AI video inpainting / OCR tracking of moving text** anywhere on screen (v1 uses a configurable static blur region over the hardcoded subtitle band).

### Anti-Goals (What Would Make This a Failure)
- **Ruined SFX/BGM:** Muting or globally lowering the entire original audio track instead of isolating vocals and ducking only during dubbed segments.
- **Broken Thai Typography:** Thai vowels and tone marks rendering as detached boxes or misaligned glyphs in burned subtitles (a common `ffmpeg`/font bug when Thai shaping/fonts are misconfigured).
- **Out-of-Sync Dubbing:** Thai voiceover drifting progressively out of sync with the video or getting abruptly truncated mid-word.
- **Silent Failure on Expired Cookies:** Crashing with cryptic errors when Douyin invalidates a session cookie instead of clearly telling the user to paste a fresh cookie.
- **Paid-Only Lock-In:** Requiring any paid API key to run the core workflow end to end.

---

## 3. Constraints & Environment

- **Target Machine:** Local macOS on Apple Silicon (`arm64`). `ffmpeg`, `yt-dlp`, `python3`, and `node`/`npm` are already installed.
- **Python ML Compatibility (Agent Call):** System `python3` is 3.15, which lacks prebuilt wheels for several audio/ML packages (`torch`, `demucs`, `faster-whisper`). The implementation must isolate Python dependencies in a dedicated Python 3.11 or 3.12 virtual environment (e.g., managed via `uv` or `pyenv`).
- **Zero-Cost Default:** Every stage of the pipeline must have a working free local/no-key default.
- **Douyin Anti-Bot Reality:** Scraping Douyin channel feeds directly requires valid browser cookies from a logged-in/verified Douyin web session. The app must store cookies locally, let the user update them easily in Settings, and surface clear status/error messages when cookies expire or trigger a captcha.
- **Local Privacy & Storage:** All videos, cookies, API keys, and outputs stay strictly on the user's local machine (never committed to git).

---

## 4. Approaches Considered

### Approach 1: Local Web App (Python Backend + Browser UI + SQLite) — **CHOSEN**
- **How it works:** A Python backend (FastAPI) runs locally on `localhost`, serving a clean Web UI in the user's browser. Python directly orchestrates Douyin scraping, `ffmpeg`, vocal separation, Whisper ASR, translation, and TTS. SQLite stores channels, discovered videos, jobs, and settings.
- **Trade-offs:** Requires launching a local server (mitigated with a 1-click `start.command` launcher) and using the browser instead of a native Applications icon. In return, it is fast to build, natively integrates Python AI/media libraries on Apple Silicon, makes interactive 9:16 frame preview & blur-box positioning straightforward, and keeps operational cost at $0 by default.

### Approach 2: Local Web App + Third-Party Douyin API (TikHub / RapidAPI) from Day 1
- **How it works:** Same local Web UI and processing pipeline as Approach 1, but Douyin channel feeds and watermark-free links are fetched via a paid/freemium third-party API.
- **Trade-offs:** Highest long-term scraping stability with no cookie maintenance, but requires third-party account signup and recurring per-request API cost. (Deferred as a pluggable provider option inside Approach 1's architecture.)

### Approach 3: Native Desktop App (Electron / Tauri + Python Sidecar)
- **How it works:** Wraps the UI in a standalone macOS `.app` bundle communicating with a bundled Python backend.
- **Trade-offs:** Native icon experience, but adds significant build, packaging, and cross-process complexity for zero functional gain in video processing.

**Why Approach 1 was chosen:** The user selected Approach 1 for zero-cost startup, fast iteration, intuitive browser-based preview/editing for blur boxes and Thai subtitles, and an extensible provider interface to plug in Approach 2's API later if needed.

---

## 5. System Design & Decisions

### 5.1 User-Decided Core Behavior
- **Discovery:** Monitor a fixed list of Douyin channels and filter by minimum like count, prioritizing videos under **3 minutes (`≤ 180s`)** (configurable per channel/video filter) and skipping photo slideshows (图文).
- **Workflow:** Semi-automatic — discover videos → user selects videos to process → review/edit Thai script & blur region → export 9:16 MP4 Shorts.
- **Thai Speech Overflow Handling:** Prompt translation to match spoken duration concisely; if a Thai line still exceeds its available slot (original duration + adjacent silence at up to `1.30x` speed), **flag that line with a warning in the Editor** so the user can shorten the Thai text before final render (preserving natural voice speed and visual sync).
- **Audio:** Keep SFX/BGM clear; remove Chinese vocals; duck background audio only during Thai dubbed speech segments.
- **Visuals:** Blur original hardcoded Chinese subtitle region; burn clear Thai subtitles on top.
- **Providers:** Flexible Free (default) and Paid API modes configurable in Settings.

### 5.2 Agent Calls (Default Proposals for Builder & User Review)
*The following design choices were filled in as sensible defaults and are marked clearly so the user can adjust any of them:*

1. **Manual Single-URL Fallback (Agent Call):** In addition to channel monitoring, include a small "Paste Douyin Video URL" input on the dashboard so the user can still process an individual video anytime even if Douyin temporarily throttles channel feed scraping.
2. **Channel Scan Depth (Agent Call):** Default each channel scan to fetch the **latest 30 videos** (protecting Douyin cookies from aggressive pagination), with an optional manual "Tải thêm" (Load older posts) action per channel when the user wants to browse deeper history.
3. **Audio Separation, Timing Overflow Detection & Ducking Pipeline (Agent Call):**
   - Use **Demucs** (`htdemucs`, 2-stem `vocals` / `no_vocals` mode, utilizing Apple Silicon MPS if stable or CPU fallback) to separate the original audio into Chinese speech (`vocals`) and BGM + SFX (`no_vocals`).
   - During the **Editor** step, estimate Thai spoken duration per line (based on Thai character/syllable speaking rate vs. available slot including adjacent silence at `1.30x`) — and verify actual TTS duration when rendering — to highlight overflowing lines with a red/amber warning badge so the user can tighten the Thai wording without burning paid TTS credits on every keystroke. If the user clicks Export with an acknowledged warning or an edge-case slight overrun occurs at TTS synthesis time, pause and flag the exact overflowing lines in the Editor before muxing.
   - Generate Thai TTS per timestamped segment. When a segment slightly exceeds its original slot (within `1.30x`), apply `ffmpeg` `atempo` (capped at `1.30x`) and borrow adjacent silence without overlapping the next segment.
   - Apply **segment-aware volume ducking** to the `no_vocals` track only during active Thai TTS timestamps (e.g., `-10 dB` to `-14 dB` with smooth ~150ms fade-in/fade-out ramps, configurable in Settings), then mix the Thai TTS track on top and loudness-normalize (`loudnorm`) for YouTube Shorts.
4. **Editor Segment Preview Behavior (Agent Call):** The per-line "Play segment preview" button in the Editor seeks and plays the **original video/audio segment** directly in the browser `<video>` element (instant, zero API cost) so the user can verify context and timing; full Thai voiceover is heard on the rendered preview video.
5. **Hardcoded Chinese Text Blur & Thai Subtitles (Agent Call):**
   - Render a configurable rectangular **blur box** (`boxblur` crop-and-overlay in `ffmpeg`) positioned over the hardcoded Chinese text area. Default to a sensible 9:16 bottom-subtitle preset (e.g., `x: 5%, y: 72%, w: 90%, h: 14%`), and let the user visually drag/resize or toggle it off on a video frame preview in the Editor.
   - Render Thai subtitles as **ASS (Advanced SubStation Alpha)** burned via `ffmpeg` + `libass` using a bundled Thai-capable font (**Noto Sans Thai** or **Prompt**, Bold, with dark outline/shadow or semi-transparent pill box) to guarantee accurate Thai vowel and tone-mark shaping.
6. **AI Provider Matrix (Agent Call):**
   - **ASR (Chinese Speech → Timestamped Text):**
     - *Free default:* Local `faster-whisper` (default model `medium` or `large-v3-turbo`, selectable in Settings).
     - *Paid option:* OpenAI Whisper API (`whisper-1`).
   - **Translation (Chinese → Natural Spoken Thai):**
     - *Free default:* Free Google Translate (`deep-translator`) with zero keys, OR Gemini API (free tier supported) when a Gemini key is entered.
     - *Paid options:* OpenAI (`gpt-4o-mini` / `gpt-4o`) or Gemini (`gemini-2.5-flash`) with a prompt tuned for concise, conversational Thai suitable for Shorts dubbing (explicitly matching spoken length to Chinese duration).
   - **TTS (Thai Voiceover):**
     - *Free default:* `edge-tts` (`th-TH-PremwadeeNeural` female, `th-TH-NiwatNeural` male).
     - *Paid options:* ElevenLabs API (multilingual v2/flash with custom voice ID) and OpenAI TTS (`tts-1` / `gpt-4o-mini-tts`).
7. **Channel Scanning Schedule (Agent Call):** Support on-demand **"Quét ngay" (Scan Now)** per channel or across all channels, plus an optional background interval check (off by default, toggleable in Settings, e.g., every 6 hours while the app is running) to avoid burning Douyin cookies unnecessarily.
8. **Storage & Launcher (Agent Call):**
   - SQLite database at `data/app.db` storing channels, discovered videos, processing jobs, subtitle segments, and settings.
   - Local folders: `data/raw/` (downloaded no-watermark MP4s), `data/work/<video_id>/` (stems, TTS clips, ASS file), `data/outputs/` (final publish-ready Shorts MP4s named cleanly with date/channel/title).
   - Root `start.command` script for 1-click launch on macOS that starts the local server and opens the browser.

---

## 6. Core Screens & User Workflow

1. **Kênh theo dõi (Channels):**
   - List of monitored Douyin channels (name, profile URL, min likes threshold, last scanned time, video count).
   - Add channel form (paste Douyin profile URL + set min likes threshold, e.g., `50,000`).
   - "Quét tất cả" (Scan All) button + per-channel scan button + Douyin cookie health badge.
   - Quick "Dán link video lẻ" (Paste single video URL) fallback bar.

2. **Video nổi bật (Discovered Feed):**
   - Card grid of discovered videos meeting the like threshold (thumbnail, caption, like count, channel name, publish date, status badge: `Mới` / `Đang phân tích` / `Chờ duyệt` / `Đã xuất`).
   - Filter by channel, status, and sort by likes / newest.
   - Action button on each card: **"Tải & Dịch"** (downloads no-watermark video, separates vocals/BGM, runs Chinese ASR + Thai translation, and moves video to `Chờ duyệt`).

3. **Chỉnh sửa & Xuất Shorts (Editor & Render):**
   - **Left Panel (9:16 Visual Preview):** Video frame/player preview with an interactive draggable/resizable **Blur Box** overlay (plus toggle on/off) and live preview of Thai subtitle placement/style.
   - **Right Panel (Script & Audio Controls):**
     - Editable timestamped table: `[Start - End] | Chinese (read-only reference) | Thai (editable text + overflow warning badge if too long) | Play original segment`.
     - Quick voice selector (Free Edge-TTS voices or configured Paid TTS voice) + ducking level control.
     - **"Xuất Shorts"** button with real-time step progress (`Tải video → Tách tiếng giữ SFX → Dịch tiếng Thái → Lồng tiếng → Làm mờ & Ghép Sub → Hoàn tất`).
   - **Completed State:** Inline playback of the final rendered Shorts MP4 + "Mở thư mục xuất" (Open in Finder) button.

4. **Cài đặt (Settings):**
   - **Douyin Source:** Provider selector (`Cookie Scraper` default / `Third-party API` extensible slot), Cookie paste box, "Kiểm tra kết nối" (Test Cookie) button.
   - **AI Engines (Free / Paid):** Dropdowns for ASR, Translation, and TTS with corresponding API key inputs and voice/model selectors.
   - **Video & Audio Defaults:** Default blur box coordinates, Thai subtitle font size/position, default ducking dB, and optional auto-scan interval.

---

## 7. Architecture & Module Boundaries

- `backend/providers/douyin/` — Abstract `DouyinProvider` interface (`fetch_channel_videos(url, min_likes)`, `download_video(video_id, dest_path)`, `test_connection()`). Default implementation: `CookieDouyinProvider`. Future slot: `ApiDouyinProvider`.
- `backend/providers/ai/` — Pluggable interfaces for `ASRProvider`, `TranslationProvider`, and `TTSProvider`, each with Free default and Paid API implementations.
- `backend/pipeline/` — Media orchestration:
  - `audio.py` — Demucs vocal/BGM separation, TTS segment timing alignment (`atempo`), dynamic segment-based ducking on `no_vocals`, final mix & loudness normalization.
  - `video.py` — Frame extraction for UI preview, ASS Thai subtitle generation, FFmpeg filtergraph combining `boxblur` overlay + `ass` subtitles + mixed audio into 9:16 H.264/AAC MP4.
- `backend/api/` & `backend/db/` — FastAPI routes, SQLite persistence, and background job runner with progress state polling/SSE.
- `frontend/` — Local Web UI built and served by FastAPI on a single localhost port (e.g., `http://localhost:8000`).

---

## 8. What's Left to the Builder

- Exact Python 3.11/3.12 virtual environment setup (`uv` or `venv`) and dependency pinning for Apple Silicon (`torch`, `demucs`, `faster-whisper`, `edge-tts`, `fastapi`, etc.).
- Exact Douyin web scraping library/method inside `CookieDouyinProvider` (e.g., `f2`, Playwright-assisted API interception, or direct signed web endpoints + `yt-dlp` fallback) — verify against live Douyin responses during implementation.
- Frontend framework choice (e.g., React + Vite + Tailwind) as long as it builds cleanly into static assets served by FastAPI on a single port.
- Exact SQLite schema, background worker implementation (thread pool / async queue), and temporary file cleanup policy.
- Exact FFmpeg filtergraph syntax for smooth volume ducking envelopes and ASS styling presets.
