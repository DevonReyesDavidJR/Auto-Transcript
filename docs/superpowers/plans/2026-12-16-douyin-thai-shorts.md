# Douyin-to-Thai YouTube Shorts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local macOS Web App that monitors curated Douyin channels for high-like videos (`≤ 3 min`), downloads watermark-free 9:16 videos, transcribes Chinese speech to editable Thai subtitles, preserves SFX/BGM with segment-aware ducking under Thai dubbing, blurs hardcoded Chinese text, and exports publish-ready YouTube Shorts MP4s.

**Architecture:** A Python 3.12 FastAPI backend (managed via `uv`) orchestrates pluggable Douyin and AI providers, local SQLite storage (`data/app.db`), and a two-stage media pipeline (`prepare` → human review/edit → `render`) using Demucs, FFmpeg, and Thai-shaped PNG subtitle overlays. A React + Vite + Tailwind frontend builds into static assets served by FastAPI on `http://127.0.0.1:8000` with a 1-click `start.command` launcher.

**Tech Stack:** Python 3.12 (`uv`), FastAPI, Uvicorn, Pydantic v2, SQLite3, `httpx`, `yt-dlp`, `demucs`, `faster-whisper`, `deep-translator`, `edge-tts`, `Pillow` (with HarfBuzz/raqm Thai shaping), `ffmpeg` (Homebrew, `boxblur` + `overlay` + `atempo` + `loudnorm`), React 19, Vite, Tailwind CSS, Pytest.

**Spec:** [2026-12-16-douyin-thai-shorts-design.md](file:///Users/9014/Desktop/Auto%20Transcript/docs/superpowers/specs/2026-12-16-douyin-thai-shorts-design.md)

## Global Constraints

- Runs locally on macOS Apple Silicon (`arm64`) using isolated Python 3.12 via `uv` (system `python3` is 3.15 and incompatible with ML wheels).
- Installed Homebrew `ffmpeg` lacks `libass`/`drawtext`; Thai subtitles MUST be rendered as transparent RGBA PNGs with proper Thai vowel/tone-mark shaping (using macOS `/System/Library/Fonts/Supplemental/SukhumvitSet.ttc` or bundled `NotoSansThai-Bold.ttf`) and composited via FFmpeg `overlay=enable='between(t,start,end)'`.
- Must work 100% Free out of the box (zero API keys required: local `faster-whisper`, `deep-translator`, `edge-tts`).
- Paid API options (Gemini, OpenAI, ElevenLabs) and third-party Douyin API must be pluggable via Settings without touching pipeline code.
- Audio MUST strip Chinese vocals (`Demucs` 2-stem), preserve SFX/BGM clearly, and duck `no_vocals` (`-10` to `-14 dB`, 150ms fade ramps) **only** during Thai dubbed intervals.
- Thai TTS speed-up (`atempo`) MUST be capped at `1.30x`; segments still overflowing after borrowing adjacent silence MUST be flagged in the Editor rather than truncated or drifted.
- Channel scanning defaults to the latest `30` videos per channel, skips Douyin photo slideshows (`aweme_type == 68`), and filters by `min_likes` and `max_duration_sec` (default `180`).
- All cookies, API keys, raw media, and outputs live under local `data/` (gitignored).

## Review Focus

1. **Expired/invalid Douyin cookie or captcha HTML response:** Douyin returns HTTP 200 with empty/captcha JSON or HTML — `CookieDouyinProvider` must raise `DouyinAuthError` with an actionable message rather than returning `[]` or crashing with `KeyError`. *(Pinned in Task 2)*
2. **Douyin photo slideshows (`aweme_type == 68`) & long videos (`> 180s`):** Channel feed contains image posts or >3-minute videos — scanner must filter them out cleanly without failing on missing video URL/duration fields. *(Pinned in Task 2)*
3. **Actual Thai TTS exceeding slot at render time:** Even if text estimation looked okay in the Editor, synthesized TTS audio exceeds `available_slot * 1.30` — `orchestrator.render_video` must pause before muxing, set video status to `overflow_blocked`, and record the overflowing segment IDs. *(Pinned in Task 4 & Task 7)*
4. **Thai combining vowels/tone marks & spaceless wrapping:** Long Thai lines without spaces and stacked tone marks (`่`, `้`, `๊`, `๋`, `ั`, `ี`) must wrap without splitting grapheme clusters and render with vertical headroom so top tone marks are never clipped. *(Pinned in Task 6)*
5. **Zero-key Free Mode vs missing Paid API key:** Empty API keys must run Free Mode seamlessly; selecting a paid provider without its API key must fail fast with a clear `400` validation error before starting a background job. *(Pinned in Task 3 & Task 8)*

---

## File Structure

- `pyproject.toml`, `.gitignore` — Python 3.12 (`uv`) dependencies, pytest config, ignore `data/`, `.venv/`, `frontend/node_modules/`.
- `backend/config.py` — Path helpers (`DATA_DIR`, `DB_PATH`, `RAW_DIR`, `WORK_DIR`, `OUTPUTS_DIR`, `THAI_FONT_PATH`) and default settings constants.
- `backend/models.py` — Pydantic models (`Channel`, `Video`, `Segment`, `BlurBox`, `JobState`, `AppSettings`, `DouyinVideoMeta`, `TimingPlan`).
- `backend/db.py` — SQLite schema initialization and CRUD repository (`Database`).
- `backend/providers/douyin/base.py` — `DouyinProvider` ABC, `DouyinAuthError`, `DouyinFetchError`.
- `backend/providers/douyin/cookie_provider.py` — `CookieDouyinProvider` (profile feed fetch with cursor, photo/duration/likes filtering, watermark-free download with `yt-dlp` fallback).
- `backend/providers/douyin/api_provider.py` — `ApiDouyinProvider` pluggable adapter for third-party APIs (TikHub/RapidAPI).
- `backend/providers/ai/base.py` — `ASRProvider`, `TranslationProvider`, `TTSProvider` ABCs + factory functions with key validation.
- `backend/providers/ai/asr.py` — `FasterWhisperASR` (local free) and `OpenAIWhisperASR` (paid).
- `backend/providers/ai/translate.py` — `FreeGoogleTranslator`, `GeminiTranslator`, `OpenAITranslator`.
- `backend/providers/ai/tts.py` — `EdgeTTSProvider` (free), `ElevenLabsTTSProvider` (paid), `OpenAITTSProvider` (paid).
- `backend/pipeline/timing.py` — Thai duration estimator, available-slot calculator (borrowing adjacent silence), `1.30x` cap check, and `build_alignment_plan`.
- `backend/pipeline/audio.py` — Demucs 2-stem vocal separation, FFmpeg `atempo` speed adjustment, segment-aware volume-ducking filtergraph builder, and loudness-normalized final mix.
- `backend/pipeline/subtitles.py` — Thai-aware line wrapper, transparent RGBA PNG subtitle card renderer, and `.srt` writer.
- `backend/pipeline/video.py` — Frame snapshot extractor + FFmpeg `boxblur` + timed PNG `overlay` + H.264/AAC 9:16 Shorts compositor.
- `backend/pipeline/orchestrator.py` — Two-stage pipeline runner (`prepare_video`, `render_video`) updating DB job progress and video status.
- `backend/api/app.py` — FastAPI REST API, media file routes, background task execution, and static SPA serving.
- `frontend/` — React + Vite + Tailwind app (4 screens: Channels, Feed, Editor with 9:16 interactive Blur Box, Settings).
- `start.command` — 1-click macOS launch script.

---

### Task 1: Project Scaffold, Config, Models & SQLite Persistence

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `backend/__init__.py`
- Create: `backend/config.py`
- Create: `backend/models.py`
- Create: `backend/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: none (foundation task).
- Produces:
  - `backend/config.py`: `AppPaths(root: Path)` with `.db_path`, `.raw_dir`, `.work_dir`, `.outputs_dir`, `.ensure_dirs()`, `resolve_thai_font() -> Path`.
  - `backend/models.py`: `BlurBox(enabled: bool = True, x_pct: float = 0.05, y_pct: float = 0.72, w_pct: float = 0.90, h_pct: float = 0.14)`, `AppSettings`, `Channel`, `Video`, `Segment`, `JobState`, `DouyinVideoMeta`.
  - `backend/db.py`: `Database(db_path: Path)` with `init_db()`, `upsert_channel(...)`, `list_channels()`, `delete_channel(channel_id)`, `upsert_video(video: DouyinVideoMeta, channel_id: int | None) -> int`, `list_videos(channel_id=None, status=None)`, `get_video(video_id)`, `update_video_status(video_id, status, **fields)`, `replace_segments(video_id, segments: list[Segment])`, `get_segments(video_id) -> list[Segment]`, `create_job(video_id, stage) -> str`, `update_job(job_id, status, progress, step, error=None)`, `get_job(job_id) -> JobState | None`, `get_settings() -> AppSettings`, `save_settings(settings: AppSettings)`.

- [ ] **Step 1: Initialize `uv` Python 3.12 project & `.gitignore`**

Create `pyproject.toml` with `requires-python = ">=3.12,<3.13"`, core dependencies (`fastapi`, `uvicorn[standard]`, `pydantic>=2.0`, `httpx`, `edge-tts`, `deep-translator`, `Pillow`, `faster-whisper`, `demucs`, `torch`, `torchaudio`, `openai`, `google-genai`, `pythainlp`, `python-multipart`) and dev dependencies (`pytest`, `pytest-asyncio`). Create `.gitignore` ignoring `.venv/`, `data/`, `frontend/node_modules/`, `frontend/dist/`, `__pycache__/`.

Run: `uv venv --python 3.12 && uv sync --dev`
Expected: `.venv` created with Python 3.12 and `pytest` runnable via `uv run pytest`.

- [ ] **Step 2: Write the failing test in `tests/test_db.py`**

```python
from pathlib import Path
from backend.db import Database
from backend.models import AppSettings, BlurBox, DouyinVideoMeta, Segment


def test_db_channel_video_segments_and_settings_roundtrip(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    db.init_db()

    ch_id = db.upsert_channel(
        name="Test Creator",
        profile_url="https://www.douyin.com/user/MS4wLjABAAAA_test",
        min_likes=50000,
        max_duration_sec=180,
    )
    assert len(db.list_channels()) == 1

    meta = DouyinVideoMeta(
        douyin_id="740000000001",
        title="Test clip",
        like_count=82000,
        duration_sec=45.0,
        cover_url="https://example.com/cover.jpg",
        video_url="https://example.com/video.mp4",
    )
    vid1 = db.upsert_video(meta, channel_id=ch_id)
    vid2 = db.upsert_video(meta, channel_id=ch_id)  # deduplicate by douyin_id
    assert vid1 == vid2
    assert db.get_video(vid1).status == "new"

    db.replace_segments(
        vid1,
        [Segment(index=0, start_sec=0.0, end_sec=2.5, zh_text="你好", th_text="สวัสดี")],
    )
    segs = db.get_segments(vid1)
    assert len(segs) == 1 and segs[0].th_text == "สวัสดี"

    settings = db.get_settings()
    assert settings.asr_provider == "faster_whisper"
    assert settings.tts_provider == "edge_tts"
    assert settings.default_blur_box == BlurBox()

    settings.ducking_db = -14.0
    db.save_settings(settings)
    assert db.get_settings().ducking_db == -14.0
```

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/test_db.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend'`.

- [ ] **Step 4: Implement `backend/config.py`, `backend/models.py`, and `backend/db.py`**

Implement `AppPaths` and `resolve_thai_font()` (checking bundled font then `/System/Library/Fonts/Supplemental/SukhumvitSet.ttc` and `/System/Library/Fonts/Thonburi.ttc`). Implement Pydantic models in `backend/models.py` with exact field names from the test and spec (`blur_box`, `overflow_segment_ids`, `raw_path`, `output_path`, `preview_frame_path`, `next_cursor`). Implement SQLite `Database` in `backend/db.py` using WAL mode and `UNIQUE(douyin_id)` deduplication.

- [ ] **Step 5: Run test to verify it passes**

Run: `uv run pytest tests/test_db.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git init && git add pyproject.toml .gitignore backend/ tests/test_db.py
git commit -m "feat: scaffold python 3.12 project, models, and sqlite persistence"
```

---

### Task 2: Douyin Provider Interface, Cookie Scraper & Filtering

**Files:**
- Create: `backend/providers/douyin/__init__.py`
- Create: `backend/providers/douyin/base.py`
- Create: `backend/providers/douyin/cookie_provider.py`
- Create: `backend/providers/douyin/api_provider.py`
- Test: `tests/test_douyin_provider.py`

**Interfaces:**
- Consumes: `DouyinVideoMeta`, `AppSettings` from `backend/models.py`.
- Produces:
  - `backend/providers/douyin/base.py`: `DouyinAuthError(Exception)`, `DouyinFetchError(Exception)`, `ChannelFeedPage(videos: list[DouyinVideoMeta], next_cursor: str | None, has_more: bool)`, `DouyinProvider` ABC with `fetch_channel_videos(profile_url: str, min_likes: int, max_duration_sec: int = 180, limit: int = 30, cursor: str | None = None) -> ChannelFeedPage`, `fetch_single_video(video_url: str) -> DouyinVideoMeta`, `download_video(meta: DouyinVideoMeta, dest_path: Path) -> Path`, `test_connection() -> bool`.
  - `backend/providers/douyin/__init__.py`: `get_douyin_provider(settings: AppSettings) -> DouyinProvider`.

- [ ] **Step 1: Write the failing tests in `tests/test_douyin_provider.py`**

Include tests pinning Review Focus #1 (expired cookie / captcha HTML raises `DouyinAuthError`) and Review Focus #2 (skips `aweme_type == 68` photo slideshows, filters out `< min_likes` and `> max_duration_sec`, extracts watermark-free URL from `play_addr`):

```python
import pytest
from backend.providers.douyin.base import DouyinAuthError
from backend.providers.douyin.cookie_provider import (
    CookieDouyinProvider,
    extract_sec_uid,
    parse_aweme_feed,
)


def test_extract_sec_uid_from_profile_url():
    url = "https://www.douyin.com/user/MS4wLjABAAAA_abc123?vid=123"
    assert extract_sec_uid(url) == "MS4wLjABAAAA_abc123"


def test_parse_aweme_feed_filters_slideshows_likes_and_duration():
    payload = {
        "status_code": 0,
        "has_more": 1,
        "max_cursor": "1700000000000",
        "aweme_list": [
            {  # Photo slideshow -> must skip
                "aweme_id": "1",
                "aweme_type": 68,
                "desc": "Photo post",
                "statistics": {"digg_count": 999999},
            },
            {  # Too long (>180s) -> must skip
                "aweme_id": "2",
                "aweme_type": 0,
                "desc": "Long video",
                "statistics": {"digg_count": 100000},
                "video": {"duration": 240000, "play_addr": {"url_list": ["https://v.douyin/2"]}},
            },
            {  # Below min_likes -> must skip
                "aweme_id": "3",
                "aweme_type": 0,
                "desc": "Low likes",
                "statistics": {"digg_count": 500},
                "video": {"duration": 30000, "play_addr": {"url_list": ["https://v.douyin/3"]}},
            },
            {  # Valid short video -> keep
                "aweme_id": "4",
                "aweme_type": 0,
                "desc": "Viral short",
                "statistics": {"digg_count": 120000},
                "video": {
                    "duration": 42000,
                    "cover": {"url_list": ["https://img.douyin/4.jpg"]},
                    "play_addr": {"url_list": ["https://v.douyin/playwm/4.mp4"]},
                },
            },
        ],
    }
    page = parse_aweme_feed(payload, min_likes=50000, max_duration_sec=180)
    assert [v.douyin_id for v in page.videos] == ["4"]
    assert "playwm" not in page.videos[0].video_url
    assert page.has_more is True
    assert page.next_cursor == "1700000000000"


def test_parse_aweme_feed_raises_auth_error_on_captcha_or_empty_html():
    with pytest.raises(DouyinAuthError):
        parse_aweme_feed("<html><body>verify captcha</body></html>", min_likes=0, max_duration_sec=180)
    with pytest.raises(DouyinAuthError):
        parse_aweme_feed({"status_code": 0, "aweme_list": None}, min_likes=0, max_duration_sec=180)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_douyin_provider.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `base.py`, `cookie_provider.py`, `api_provider.py`, and factory**

Implement `CookieDouyinProvider` using `httpx.Client` with Douyin web headers + user cookie, replacing `playwm` with `play` for watermark-free direct URLs, and falling back to `yt-dlp` subprocess (`--cookies-from-browser` or cookie header) in `download_video` when direct download fails. Implement `ApiDouyinProvider` reading `douyin_api_base_url` and `douyin_api_key` from `AppSettings` so third-party APIs can be enabled from Settings without code changes.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_douyin_provider.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/providers/douyin/ tests/test_douyin_provider.py
git commit -m "feat: add pluggable douyin provider with cookie scraper and feed filters"
```

---

### Task 3: Pluggable AI Providers (ASR, Translation, TTS) — Free & Paid

**Files:**
- Create: `backend/providers/ai/__init__.py`
- Create: `backend/providers/ai/base.py`
- Create: `backend/providers/ai/asr.py`
- Create: `backend/providers/ai/translate.py`
- Create: `backend/providers/ai/tts.py`
- Test: `tests/test_ai_providers.py`

**Interfaces:**
- Consumes: `AppSettings`, `Segment` from `backend/models.py`.
- Produces:
  - `backend/providers/ai/base.py`: `ProviderConfigError(ValueError)`, `ASRProvider.transcribe(audio_path: Path) -> list[Segment]`, `TranslationProvider.translate_segments(segments: list[Segment]) -> list[Segment]`, `TTSProvider.synthesize(text: str, output_path: Path, voice: str | None = None) -> Path`.
  - `backend/providers/ai/__init__.py`: `get_asr_provider(settings: AppSettings) -> ASRProvider`, `get_translation_provider(settings: AppSettings) -> TranslationProvider`, `get_tts_provider(settings: AppSettings) -> TTSProvider`, `validate_provider_settings(settings: AppSettings) -> None`.

- [ ] **Step 1: Write the failing tests in `tests/test_ai_providers.py`**

Pin Review Focus #5 (default empty keys resolve to Free providers; paid provider without API key raises `ProviderConfigError`):

```python
import pytest
from backend.models import AppSettings
from backend.providers.ai import (
    get_asr_provider,
    get_translation_provider,
    get_tts_provider,
    validate_provider_settings,
)
from backend.providers.ai.asr import FasterWhisperASR
from backend.providers.ai.base import ProviderConfigError
from backend.providers.ai.translate import FreeGoogleTranslator
from backend.providers.ai.tts import EdgeTTSProvider


def test_default_settings_resolve_to_free_providers_with_no_keys():
    settings = AppSettings()
    validate_provider_settings(settings)
    assert isinstance(get_asr_provider(settings), FasterWhisperASR)
    assert isinstance(get_translation_provider(settings), FreeGoogleTranslator)
    assert isinstance(get_tts_provider(settings), EdgeTTSProvider)


def test_paid_provider_without_key_fails_fast():
    settings = AppSettings(tts_provider="elevenlabs", elevenlabs_api_key="")
    with pytest.raises(ProviderConfigError, match="ElevenLabs"):
        validate_provider_settings(settings)

    settings_oai = AppSettings(translation_provider="openai", openai_api_key="")
    with pytest.raises(ProviderConfigError, match="OpenAI"):
        validate_provider_settings(settings_oai)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_ai_providers.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement ASR, Translation, and TTS providers**

- `asr.py`: `FasterWhisperASR` (`language="zh"`, `vad_filter=True`, lazy model loading) and `OpenAIWhisperASR` (`whisper-1`, `response_format="verbose_json"`).
- `translate.py`: `FreeGoogleTranslator` (`deep_translator.GoogleTranslator(source="zh-CN", target="th")`), `GeminiTranslator` (`google-genai`), and `OpenAITranslator` (`openai`) — LLM translators send numbered JSON segments with an explicit prompt requiring **concise conversational Thai matching each segment's spoken duration in seconds** and returning strictly the same segment count.
- `tts.py`: `EdgeTTSProvider` (`edge_tts.Communicate`, default `th-TH-PremwadeeNeural`, also supporting `th-TH-NiwatNeural`), `ElevenLabsTTSProvider` (`httpx` call to `eleven_multilingual_v2`), and `OpenAITTSProvider` (`tts-1`).

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_ai_providers.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/providers/ai/ tests/test_ai_providers.py
git commit -m "feat: add pluggable free and paid ASR, translation, and Thai TTS providers"
```

---

### Task 4: Thai Timing Estimator, Overflow Detection & Alignment Plan

**Files:**
- Create: `backend/pipeline/__init__.py`
- Create: `backend/pipeline/timing.py`
- Test: `tests/test_timing.py`

**Interfaces:**
- Consumes: `Segment` from `backend/models.py`.
- Produces:
  - `backend/pipeline/timing.py`:
    - `MAX_ATEMPO = 1.30`
    - `estimate_thai_duration_sec(text: str) -> float`
    - `compute_available_slot(segments: list[Segment], index: int, video_duration_sec: float) -> float` (segment duration + borrowable silence up to `0.15s` before next segment)
    - `annotate_estimated_overflow(segments: list[Segment], video_duration_sec: float) -> list[Segment]` (sets `estimated_overflow: bool` and `max_recommended_chars: int` on each segment)
    - `SegmentAudioPlacement(index: int, target_start_sec: float, target_end_sec: float, atempo: float, overflow: bool)`
    - `build_alignment_plan(segments: list[Segment], actual_durations_sec: list[float], video_duration_sec: float) -> list[SegmentAudioPlacement]`

- [ ] **Step 1: Write the failing tests in `tests/test_timing.py`**

Pin Review Focus #3 (1.30x cap, borrowing adjacent silence, flagging overflow without truncation/overlap):

```python
from backend.models import Segment
from backend.pipeline.timing import (
    MAX_ATEMPO,
    annotate_estimated_overflow,
    build_alignment_plan,
)


def test_alignment_borrows_silence_and_caps_atempo_at_1_30():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好", th_text="สวัสดีครับ"),
        Segment(index=1, start_sec=3.0, end_sec=5.0, zh_text="再见", th_text="ลาก่อน"),
    ]
    # Segment 0 actual TTS is 3.2s; slot = 2.0 + 0.85 (leaving 0.15s gap) = 2.85s -> atempo ~ 1.12 <= 1.30
    plan = build_alignment_plan(segs, actual_durations_sec=[3.2, 1.8], video_duration_sec=6.0)
    assert plan[0].overflow is False
    assert 1.0 < plan[0].atempo <= MAX_ATEMPO
    assert plan[0].target_end_sec <= 2.85 + 1e-3
    assert plan[1].overflow is False
    assert plan[1].atempo == 1.0


def test_alignment_flags_overflow_when_exceeding_1_30x_slot():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="快", th_text="ประโยคภาษาไทยที่ยาวมากๆ"),
        Segment(index=1, start_sec=2.1, end_sec=4.0, zh_text="好", th_text="ดี"),
    ]
    # Available slot is ~2.0s; 4.0s TTS requires 2.0x > 1.30x -> must flag overflow
    plan = build_alignment_plan(segs, actual_durations_sec=[4.0, 1.5], video_duration_sec=5.0)
    assert plan[0].overflow is True
    assert plan[1].overflow is False


def test_annotate_estimated_overflow_flags_long_thai_text():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=1.0, zh_text="走", th_text="นี่คือข้อความภาษาไทยที่ยาวเกินไปมากสำหรับหนึ่งวินาที"),
    ]
    annotated = annotate_estimated_overflow(segs, video_duration_sec=1.2)
    assert annotated[0].estimated_overflow is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_timing.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/pipeline/timing.py`**

Use ~13 Thai base characters/sec (ignoring combining marks `\u0e31`, `\u0e34-\u0e3a`, `\u0e47-\u0e4e`) for `estimate_thai_duration_sec`. In `build_alignment_plan`, allow borrowing silence up to `next.start_sec - 0.15` (or `video_duration_sec` for last segment), compute `needed_atempo = actual_dur / slot`, mark `overflow = needed_atempo > MAX_ATEMPO`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_timing.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/pipeline/ tests/test_timing.py
git commit -m "feat: add Thai duration estimation, silence borrowing, and overflow alignment plan"
```

---

### Task 5: Audio Pipeline — Demucs Separation, Speed Alignment & Segment-Aware Ducking

**Files:**
- Create: `backend/pipeline/audio.py`
- Test: `tests/test_audio.py`

**Interfaces:**
- Consumes: `SegmentAudioPlacement` from `backend/pipeline/timing.py`.
- Produces:
  - `backend/pipeline/audio.py`:
    - `probe_audio_duration(path: Path) -> float`
    - `separate_vocals_demucs(video_path: Path, work_dir: Path) -> tuple[Path, Path]` (returns `(vocals_wav, no_vocals_wav)`)
    - `build_ducking_volume_expr(intervals: list[tuple[float, float]], duck_db: float = -12.0, ramp_sec: float = 0.15) -> str`
    - `mix_dubbed_audio(no_vocals_path: Path, tts_clips: list[tuple[Path, SegmentAudioPlacement]], output_audio_path: Path, duck_db: float = -12.0) -> Path`

- [ ] **Step 1: Write the failing tests in `tests/test_audio.py`**

Test `build_ducking_volume_expr` directly AND run an actual `ffmpeg` synthesis test with generated sine-wave `no_vocals.wav` + short TTS clip to verify `mix_dubbed_audio` produces a valid mixed audio file where non-dubbed regions remain full volume and dubbed intervals are ducked cleanly:

```python
import subprocess
from pathlib import Path
from backend.pipeline.audio import build_ducking_volume_expr, mix_dubbed_audio, probe_audio_duration
from backend.pipeline.timing import SegmentAudioPlacement


def test_ducking_expr_only_ducks_during_speech_intervals():
    expr = build_ducking_volume_expr([(1.0, 2.5), (4.0, 5.0)], duck_db=-12.0, ramp_sec=0.15)
    assert "between(t," in expr
    assert "1.000" in expr and "2.500" in expr
    assert "4.000" in expr and "5.000" in expr


def test_mix_dubbed_audio_with_real_ffmpeg(tmp_path: Path):
    bgm = tmp_path / "no_vocals.wav"
    tts = tmp_path / "seg0.wav"
    out = tmp_path / "mixed.m4a"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(bgm)], check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=1.5", str(tts)], check=True, capture_output=True)

    placement = SegmentAudioPlacement(index=0, target_start_sec=1.0, target_end_sec=2.25, atempo=1.2, overflow=False)
    result = mix_dubbed_audio(bgm, [(tts, placement)], out, duck_db=-12.0)
    assert result.exists()
    dur = probe_audio_duration(result)
    assert 3.8 <= dur <= 4.3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_audio.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/pipeline/audio.py`**

- `separate_vocals_demucs`: extracts 44.1kHz stereo WAV via `ffmpeg`, invokes `demucs --two-stems=vocals -n htdemucs -o <work_dir>/demucs <wav>` (using `sys.executable -m demucs` with MPS fallback to CPU if MPS errors), returns `(vocals.wav, no_vocals.wav)`.
- `build_ducking_volume_expr`: generates a piecewise FFmpeg `volume` expression returning `1.0` outside speech intervals, smoothly ramping down over `ramp_sec` to `10**(duck_db/20)` during `[start, end]`, and ramping back to `1.0`.
- `mix_dubbed_audio`: applies `volume=eval=frame` on `no_vocals`, applies `atempo` + `adelay` on each TTS clip, mixes with `amix=inputs=N:duration=first:normalize=0`, and applies `loudnorm=I=-14:TP=-1.5:LRA=11`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_audio.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/pipeline/audio.py tests/test_audio.py
git commit -m "feat: add demucs vocal separation and segment-aware audio ducking mix"
```

---

### Task 6: Thai Subtitle PNG Renderer & Video Blur/Overlay Compositor

**Files:**
- Create: `backend/pipeline/subtitles.py`
- Create: `backend/pipeline/video.py`
- Test: `tests/test_video_pipeline.py`

**Interfaces:**
- Consumes: `BlurBox`, `Segment` from `backend/models.py`; `resolve_thai_font` from `backend/config.py`.
- Produces:
  - `backend/pipeline/subtitles.py`:
    - `wrap_thai_text(text: str, max_chars_per_line: int = 24) -> list[str]` (uses `pythainlp.tokenize.word_tokenize` so Thai words & grapheme clusters are never split mid-syllable)
    - `render_subtitle_png(text: str, output_path: Path, frame_width: int, font_path: Path, font_size: int = 48) -> Path`
    - `write_srt(segments: list[Segment], output_path: Path) -> Path`
  - `backend/pipeline/video.py`:
    - `extract_preview_frame(video_path: Path, output_jpg: Path, at_sec: float = 1.0) -> tuple[int, int]` (returns `(width, height)`)
    - `render_shorts_video(raw_video: Path, mixed_audio: Path, segments: list[Segment], subtitle_pngs: list[tuple[Path, float, float]], blur_box: BlurBox, output_mp4: Path, sub_y_pct: float = 0.75) -> Path`

- [ ] **Step 1: Write the failing tests in `tests/test_video_pipeline.py`**

Pin Review Focus #4 (Thai spaceless wrapping + stacked tone marks not clipped) AND verify real `ffmpeg` `boxblur` + PNG `overlay` render produces a valid 9:16 MP4:

```python
import subprocess
from pathlib import Path
from PIL import Image
from backend.config import resolve_thai_font
from backend.models import BlurBox, Segment
from backend.pipeline.subtitles import render_subtitle_png, wrap_thai_text, write_srt
from backend.pipeline.video import extract_preview_frame, render_shorts_video


def test_wrap_thai_text_breaks_on_word_boundaries():
    text = "วันนี้เราจะมาดูคลิปยอดฮิตจากโต่วอินที่มีคนกดหัวใจเกินแสนครั้งเลยทีเดียว"
    lines = wrap_thai_text(text, max_chars_per_line=22)
    assert len(lines) >= 2
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_render_subtitle_png_has_headroom_for_thai_tone_marks(tmp_path: Path):
    png_path = tmp_path / "sub.png"
    render_subtitle_png("กี้ปึ้ดน้ำผึ้งชั้นดี", png_path, frame_width=1080, font_path=resolve_thai_font(), font_size=52)
    img = Image.open(png_path)
    assert img.mode == "RGBA"
    assert img.width <= 1080 and img.height > 60
    # Top row should be transparent padding (tone marks never clipped at y=0)
    top_alpha = [img.getpixel((x, 0))[3] for x in range(img.width)]
    assert max(top_alpha) == 0


def test_render_shorts_video_applies_blur_and_overlay(tmp_path: Path):
    raw_vid = tmp_path / "raw.mp4"
    audio = tmp_path / "mixed.m4a"
    out_mp4 = tmp_path / "final.mp4"
    sub_png = tmp_path / "sub0.png"

    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=540x960:rate=30:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw_vid)],
        check=True, capture_output=True,
    )
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", str(audio)], check=True, capture_output=True)
    w, h = extract_preview_frame(raw_vid, tmp_path / "preview.jpg", at_sec=0.5)
    assert (w, h) == (540, 960)

    render_subtitle_png("ทดสอบซับไทย", sub_png, frame_width=w, font_path=resolve_thai_font(), font_size=32)
    segs = [Segment(index=0, start_sec=0.2, end_sec=1.8, zh_text="测试", th_text="ทดสอบซับไทย")]
    write_srt(segs, tmp_path / "final.srt")

    result = render_shorts_video(
        raw_video=raw_vid,
        mixed_audio=audio,
        segments=segs,
        subtitle_pngs=[(sub_png, 0.2, 1.8)],
        blur_box=BlurBox(enabled=True, x_pct=0.05, y_pct=0.72, w_pct=0.90, h_pct=0.14),
        output_mp4=out_mp4,
    )
    assert result.exists() and result.stat().st_size > 1000
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_video_pipeline.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/pipeline/subtitles.py` and `backend/pipeline/video.py`**

- `subtitles.py`: Use `pythainlp.tokenize.word_tokenize(text, engine="newmm")` to wrap lines cleanly. Render centered white bold Thai text with dark stroke + semi-transparent rounded dark pill background and generous top/bottom padding (`>= 18px`) onto an RGBA Pillow image.
- `video.py`: Build FFmpeg `filter_complex`: if `blur_box.enabled`, `[0:v]split[base][blursrc];[blursrc]crop=W:H:X:Y,boxblur=18:2[blurred];[base][blurred]overlay=X:Y[v0]`, then chain `[v{i}][{i+2}:v]overlay=(W-w)/2:H*{sub_y_pct}-h/2:enable='between(t,{start:.3f},{end:.3f})'[v{i+1}]` for each subtitle PNG, muxing with `mixed_audio` (`-c:v libx264 -preset fast -crf 20 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart`).

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_video_pipeline.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/pipeline/subtitles.py backend/pipeline/video.py tests/test_video_pipeline.py
git commit -m "feat: add Thai PNG subtitle renderer and FFmpeg blur+overlay Shorts compositor"
```

---

### Task 7: Two-Stage Pipeline Orchestrator (Prepare & Render Jobs)

**Files:**
- Create: `backend/pipeline/orchestrator.py`
- Test: `tests/test_orchestrator.py`

**Interfaces:**
- Consumes: `Database`, `AppPaths`, `DouyinProvider`, `ASRProvider`, `TranslationProvider`, `TTSProvider`, `timing`, `audio`, `subtitles`, `video`.
- Produces:
  - `backend/pipeline/orchestrator.py`:
    - `PipelineOrchestrator(db: Database, paths: AppPaths)`
    - `prepare_video(video_id: int, job_id: str) -> None` (download → preview frame → Demucs → Chinese ASR → Thai translation → annotate estimated overflow → status `review_ready`)
    - `render_video(video_id: int, job_id: str, allow_overflow: bool = False) -> None` (synthesize Thai TTS → build alignment plan → if any `overflow` and not `allow_overflow`, set status `overflow_blocked` with `overflow_segment_ids` and return → mix ducked audio → render Thai PNGs + `.srt` → render final 9:16 MP4 → status `exported`).

- [ ] **Step 1: Write the failing test in `tests/test_orchestrator.py`**

Mock external providers (`DouyinProvider`, `ASR`, `Translation`, `TTS`, `Demucs`, `video.render_shorts_video`) to test both full happy path AND Review Focus #3 (`overflow_blocked` pauses before muxing and records overflowing segment IDs):

```python
from pathlib import Path
from unittest.mock import MagicMock
from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta, Segment
from backend.pipeline.orchestrator import PipelineOrchestrator


def test_render_pauses_with_overflow_blocked_when_tts_exceeds_slot(tmp_path: Path, monkeypatch):
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()

    vid_id = db.upsert_video(
        DouyinVideoMeta(douyin_id="999", title="Clip", like_count=90000, duration_sec=4.0, video_url="http://x"),
        channel_id=None,
    )
    raw = paths.raw_dir / "999.mp4"
    no_vocals = paths.work_dir / str(vid_id) / "no_vocals.wav"
    no_vocals.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"fake")
    no_vocals.write_bytes(b"fake")
    db.update_video_status(vid_id, "review_ready", raw_path=str(raw), no_vocals_path=str(no_vocals))
    db.replace_segments(vid_id, [Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="你好", th_text="ยาวมาก")])

    fake_tts = MagicMock()
    fake_tts.synthesize.side_effect = lambda text, out, voice=None: out.write_bytes(b"tts") or out
    monkeypatch.setattr("backend.pipeline.orchestrator.get_tts_provider", lambda s: fake_tts)
    monkeypatch.setattr("backend.pipeline.orchestrator.probe_audio_duration", lambda p: 3.5)  # 3.5s > 1.5s * 1.30

    orch = PipelineOrchestrator(db, paths)
    job_id = db.create_job(vid_id, "render")
    orch.render_video(vid_id, job_id, allow_overflow=False)

    video = db.get_video(vid_id)
    assert video.status == "overflow_blocked"
    assert video.overflow_segment_ids == [0]
    assert db.get_job(job_id).status == "blocked"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_orchestrator.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/pipeline/orchestrator.py`**

Implement `prepare_video` and `render_video` with granular progress updates (`10%`, `30%`, `55%`, `80%`, `100%`) and clean error capture on `JobState`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_orchestrator.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/pipeline/orchestrator.py tests/test_orchestrator.py
git commit -m "feat: add two-stage prepare and render pipeline orchestrator"
```

---

### Task 8: FastAPI Backend, Media Streaming & Settings Validation

**Files:**
- Create: `backend/api/__init__.py`
- Create: `backend/api/app.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Database`, `AppPaths`, `PipelineOrchestrator`, `get_douyin_provider`, `validate_provider_settings`.
- Produces:
  - `create_app(root_dir: Path | None = None) -> FastAPI` exposing:
    - `GET/POST/DELETE /api/channels`, `POST /api/channels/{id}/scan`, `POST /api/channels/scan-all`
    - `POST /api/videos/from-url` (single-URL fallback)
    - `GET /api/videos`, `GET /api/videos/{id}`, `PUT /api/videos/{id}/segments`, `PUT /api/videos/{id}/blur-box`
    - `POST /api/videos/{id}/prepare`, `POST /api/videos/{id}/render` (returns `{job_id}`; validates provider keys before queueing)
    - `POST /api/videos/{id}/open-output-folder` (macOS `open -R`)
    - `GET /api/jobs/{job_id}`
    - `GET/PUT /api/settings`, `POST /api/douyin/test-cookie`
    - `/media/raw/...`, `/media/work/...`, `/media/outputs/...` static mounts + SPA fallback to `frontend/dist/index.html`.

- [ ] **Step 1: Write the failing tests in `tests/test_api.py`**

Test channel CRUD, settings save + Review Focus #5 (400 error when paid provider key is missing on `/prepare` or `/render`), segment update returning refreshed `estimated_overflow`, and Douyin `DouyinAuthError` returning HTTP `401` with actionable Vietnamese message:

```python
from pathlib import Path
from fastapi.testclient import TestClient
from backend.api.app import create_app


def test_channels_settings_and_paid_key_validation(tmp_path: Path):
    client = TestClient(create_app(root_dir=tmp_path))

    r = client.post("/api/channels", json={
        "name": "Creator A",
        "profile_url": "https://www.douyin.com/user/MS4wLjABAAAA_demo",
        "min_likes": 50000,
        "max_duration_sec": 180,
    })
    assert r.status_code == 200
    assert len(client.get("/api/channels").json()) == 1

    # Saving paid TTS without key should return 400
    bad = client.put("/api/settings", json={"tts_provider": "elevenlabs", "elevenlabs_api_key": ""})
    assert bad.status_code == 400
    assert "ElevenLabs" in bad.json()["detail"]

    # Free mode settings succeed
    ok = client.put("/api/settings", json={"tts_provider": "edge_tts", "ducking_db": -13.0})
    assert ok.status_code == 200
    assert client.get("/api/settings").json()["ducking_db"] == -13.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/api/app.py`**

Wire all routes, `BackgroundTasks` execution for `prepare_video` / `render_video`, an optional FastAPI `lifespan` background loop that scans channels when `settings.auto_scan_interval_hours > 0` (off/`0` by default), `DouyinAuthError` -> HTTP `401`, `ProviderConfigError` -> HTTP `400`, and optional static mount of `frontend/dist`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_api.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/api/ tests/test_api.py
git commit -m "feat: add FastAPI backend routes, media serving, and provider validation"
```

---

### Task 9: Local Web UI (4 Views, Interactive 9:16 Blur Box) & 1-Click macOS Launcher

**Files:**
- Create: `frontend/package.json`, `frontend/vite.config.ts`, `frontend/index.html`, `frontend/src/main.tsx`, `frontend/src/App.tsx`, `frontend/src/api.ts`
- Create: `frontend/src/pages/ChannelsPage.tsx`
- Create: `frontend/src/pages/FeedPage.tsx`
- Create: `frontend/src/pages/EditorPage.tsx`
- Create: `frontend/src/pages/SettingsPage.tsx`
- Create: `frontend/src/components/BlurBoxPreview.tsx`
- Create: `start.command`

**Interfaces:**
- Consumes: FastAPI REST endpoints from Task 8 (`/api/*`, `/media/*`).
- Produces: Built SPA in `frontend/dist/` served by FastAPI on `http://127.0.0.1:8000`, plus executable `start.command`.

- [ ] **Step 1: Scaffold Vite + React + Tailwind frontend**

Run: `npm create vite@latest frontend -- --template react-ts && cd frontend && npm install tailwindcss @tailwindcss/vite lucide-react`
Expected: `frontend/package.json` installed cleanly.

- [ ] **Step 2: Build the 4 pages and interactive 9:16 `BlurBoxPreview` component**

- `ChannelsPage.tsx`: Add channel form (profile URL, min likes, max duration default `180s`), channel table with "Quét ngay", "Tải thêm", "Quét tất cả", cookie health badge, and "Dán link video lẻ" fallback input.
- `FeedPage.tsx`: Filterable grid (by channel, status, sort by likes/newest) with thumbnails, like count, duration, status badges, and "Tải & Dịch" button.
- `EditorPage.tsx` + `BlurBoxPreview.tsx`:
  - Left: 9:16 video player/frame with draggable & resizable Blur Box overlay (toggle on/off, saves `x_pct, y_pct, w_pct, h_pct` to `/api/videos/{id}/blur-box`) and live Thai subtitle position preview.
  - Right: Editable segment table (`[Start - End] | Tiếng Trung | Tiếng Thái` with red/amber overflow badge when `estimated_overflow` or in `overflow_segment_ids` + **Play original segment** button seeking `<video>` directly), voice selector, ducking dB slider, "Xuất Shorts" button, live job progress bar, final video preview player, and "Mở thư mục xuất" button.
- `SettingsPage.tsx`: Douyin provider (`Cookie Scraper` / `Third-party API`), cookie textarea + "Kiểm tra kết nối", Free/Paid selectors & API key inputs for ASR, Translation, TTS, plus default blur box and ducking controls.

- [ ] **Step 3: Create `start.command` and build frontend**

Create `start.command` (`chmod +x start.command`) that `cd`s to the repo root, opens `http://127.0.0.1:8000` after a short delay, and runs `uv run uvicorn backend.api.app:app --host 127.0.0.1 --port 8000`.

Run: `cd frontend && npm run build`
Expected: `frontend/dist/index.html` built with zero TypeScript or Vite errors.

- [ ] **Step 4: Run full backend test suite & end-to-end smoke check**

Run: `uv run pytest -v`
Expected: All tests PASS. Start server briefly and verify `GET http://127.0.0.1:8000/` returns `200` serving the built UI and `GET http://127.0.0.1:8000/api/settings` returns valid JSON.

- [ ] **Step 5: Commit**

```bash
git add frontend/ start.command
git commit -m "feat: add local web UI with 9:16 blur-box editor and macOS launcher"
```
