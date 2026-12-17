# Local Vision Judge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local vision model (Qwen2.5-VL via Ollama) judges every on-screen text track that OCR finds: its role, whether to blur it, whether to translate it, and where to place its Thai.

**Architecture:** A new `backend/pipeline/vision_judge.py` picks keyframes, draws numbered boxes on them, asks Ollama, and returns verdicts per track. `scan_screen` takes an optional judge and runs it while its sampled frames still exist; `track_boxes` and `track_notes` apply the verdicts. The orchestrator builds the judge from settings, reports its status, and now scans with notes for Series too. The renderer resolves `placement`.

**Tech Stack:** Python 3.12, FastAPI, httpx, Pillow, pydantic v2, React + TypeScript (Vite), pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-local-vision-judge-design.md`

## Global Constraints

- Ollama `/api/chat` with base64 `images`, a JSON schema in `format`, `stream: false`, `options.temperature: 0`. Model presence via `/api/tags`.
- Default model `qwen2.5vl:7b`; base URL from the existing `AppSettings.ollama_base_url`.
- At most 30 judged frames per video; frames downscaled so the long side is ≤ 1280 px; 60 s timeout per frame.
- Roles: `caption`, `title`, `label`, `watermark`, `not_text`. Placement: `in_place`, `above`, `below`.
- No blur only when role is `not_text` or `watermark` with confidence ≥ 0.7. Otherwise blur, whatever the judge says.
- No judge (setting off, Ollama down, model missing, any error): behave exactly as today and record a one-line reason. Never fail a scan or an export because of the judge.
- Old saved data without the new fields must load (all new fields have defaults).
- No new Python dependencies (httpx and Pillow are already there).
- UI copy is Vietnamese.

## Review Focus

- Ollama returns malformed JSON, or numbers not drawn on the frame: those items are ignored, and the tracks keep the rule outcome. Test in Task 2.
- Ollama stops answering partway through (connection refused after frame 3): stop asking, keep the verdicts so far, report "AI dừng giữa chừng". Test in Task 2.
- The judge says `blur: false` for a caption with any role other than `not_text`/`watermark`: it is still blurred. Test in Task 3.
- A video with no Chinese text: the judge is never called, so no model swap happens. Test in Task 3.
- The model is installed as `qwen2.5vl:latest`, or the setting has no tag: the presence check treats `name` and `name:latest` as the same. Test in Task 2.

---

### Task 1: Data fields

**Files:**
- Modify: `backend/models.py`
- Test: `tests/test_vision_judge.py` (new)

**Interfaces:**
- Produces:
  - `CaptionBox.role: str = ""`
  - `ScreenNote.role: str = ""`
  - `ScreenNote.placement: str = Field("in_place", pattern=r"^(in_place|above|below)$")`
  - `ScreenNote.h_pct: float = Field(0.0, ge=0, le=1)` (the original block's height)
  - `AppSettings.vision_judge: bool = True`
  - `AppSettings.vision_model: str = "qwen2.5vl:7b"`

- [ ] **Step 1:** Write `test_old_saved_notes_and_boxes_still_load`: `ScreenNote.model_validate({"start_sec": 0, "end_sec": 1, "zh_text": "字"})` has `role == ""`, `placement == "in_place"`, `h_pct == 0`. `CaptionBox` from the old six keys has `role == ""`. `AppSettings()` has `vision_judge is True` and `vision_model == "qwen2.5vl:7b"`.
- [ ] **Step 2:** Run `.venv/bin/python -m pytest tests/test_vision_judge.py -v`. Expected: FAIL (no attribute `role`).
- [ ] **Step 3:** Add the fields listed under Produces.
- [ ] **Step 4:** Run the test. Expected: PASS. Then run `tests/test_finder.py` and update its notes-roundtrip expected dict with `"role": "", "placement": "in_place", "h_pct": 0.0`.
- [ ] **Step 5:** Commit `backend/models.py tests/test_vision_judge.py tests/test_finder.py`: "Add role and placement fields for the vision judge".

### Task 2: The judge module

**Files:**
- Create: `backend/pipeline/vision_judge.py`
- Test: `tests/test_vision_judge.py`

**Interfaces:**
- Consumes: track dicts from `screen_text.text_tracks`: `{"first", "last", "samples": [(i, block)], "best": block}`. Block keys: `x0 y0 x1 y1 text han score size color lines`. Frame `i` is the i-th path from `sample_frames`.
- Produces:
  - `@dataclass Verdict(role: str, blur: bool, translate: bool, placement: str, confidence: float)`
  - `class VisionJudge(base_url: str, model: str, post=httpx.post, get=httpx.get)`, where `post` and `get` are injectable for tests.
    - `.available() -> bool`: GET `/api/tags`; true when a model `name` equals `model` or `model + ":latest"`, or `model` equals `name` without `:latest`. Sets `.message` when false.
    - `.judge(tracks: list[dict], frames: list[Path]) -> dict[int, Verdict]`: keyed by the track's index in `tracks`. Never raises. Sets `.message` (Vietnamese, one line) to "AI đã phán đoán N vùng chữ", "AI dừng giữa chừng: …" or "Bỏ qua AI: …".
  - `pick_frames(tracks: list[dict], limit: int = 30) -> list[tuple[int, list[int]]]`: (frame index, track indexes shown on it).
  - `mark_frame(path: Path, boxes: list[tuple[int, tuple[float, float, float, float]]]) -> bytes`: JPEG bytes, long side ≤ 1280, each box outlined and numbered.

- [ ] **Step 1:** Write these tests. Use fake `post`/`get` that return canned JSON, and frames written with Pillow into `tmp_path`.
  - `test_pick_frames_covers_every_track_once_and_caps_at_limit`: 40 tracks each best on its own frame, `limit=30` gives 30 frames. Two tracks whose best samples share frame 5 give one entry `(5, [0, 1])`.
  - `test_mark_frame_downscales_to_1280`: a 2160×3840 frame gives a JPEG whose long side is 1280.
  - `test_judge_maps_numbers_back_to_tracks`: the fake reply `[{"n": 1, "role": "label", "blur": true, "translate": false, "placement": "above", "confidence": 0.9}]` gives `{track_index: Verdict("label", True, False, "above", 0.9)}`.
  - `test_malformed_reply_and_unknown_numbers_are_ignored`: a reply that is not JSON, and `n: 99`, both give `{}` for those, no exception.
  - `test_stops_after_connection_refused_and_keeps_earlier_verdicts`: `post` succeeds twice, then raises `httpx.ConnectError`. The result has the first two frames' verdicts, `post` is not called again, and `message` starts with "AI dừng giữa chừng".
  - `test_available_accepts_latest_tag`: tags `[{"name": "qwen2.5vl:latest"}]` with model `qwen2.5vl` → True. `[{"name": "qwen2.5:7b"}]` with model `qwen2.5vl:7b` → False, and the message contains `ollama pull qwen2.5vl:7b`.
- [ ] **Step 2:** Run them. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement the module.
  - Request body: `{"model", "messages": [{"role": "user", "content": PROMPT, "images": [b64]}], "format": SCHEMA, "stream": False, "options": {"temperature": 0}}`, `timeout=60`.
  - `SCHEMA` is an array of objects with `n`, `role` (enum of the five roles), `blur`, `translate`, `placement` (enum), `confidence`.
  - `PROMPT` says: this is a frame of a Chinese cooking short being subtitled into Thai; each numbered box is text OCR found; for each number, say what it is and whether Thai viewers need it; `above`/`below` only if the Thai in place would cover hands, faces or food.
  - When a track appears on several judged frames, keep the verdict with the highest confidence.
  - A timeout on one frame skips that frame. A connection error stops the run.
- [ ] **Step 4:** Run the tests. Expected: PASS.
- [ ] **Step 5:** Commit `backend/pipeline/vision_judge.py tests/test_vision_judge.py`: "Add a local vision judge over OCR text tracks".

### Task 3: Scan applies verdicts

**Files:**
- Modify: `backend/pipeline/screen_text.py` (`scan_screen`, `track_boxes`, `track_notes`)
- Test: `tests/test_screen_text.py`

**Interfaces:**
- Consumes: `VisionJudge.judge`, `Verdict` (Task 2).
- Produces:
  - `scan_screen(video, segments, judge: VisionJudge | None = None) -> tuple[list[CaptionBox], list[ScreenNote]]`. The judge runs inside the temp-dir block, only when there is at least one track, and stores `track["verdict"]`.
  - `track_boxes` skips tracks whose verdict role is `not_text`/`watermark` with confidence ≥ 0.7, and sets `CaptionBox.role`.
  - `track_notes` skips tracks with `translate: False` or the skipped roles. It sets `role`, `placement` and `h_pct` (median block height).

- [ ] **Step 1:** Write these tests on hand-made tracks with verdicts attached:
  - `test_judge_can_drop_misreads_and_watermarks_but_not_captions`: `not_text` at 0.9 gives no box. `not_text` at 0.5 gives a box. `caption` with `blur=False` gives a box (blur wins).
  - `test_judge_decides_translation_and_placement`: `label` with `translate=False` gives no note. `title` with placement `above` gives a note with `placement == "above"`, `role == "title"` and `h_pct` > 0.
  - `test_no_text_means_no_judge_call`: `scan_screen` on a video whose OCR finds nothing (monkeypatch `read_frame` to return `[]`) never calls a judge whose `judge` method raises.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement as listed under Produces.
- [ ] **Step 4:** Run `tests/test_screen_text.py`. Expected: all pass.
- [ ] **Step 5:** Commit: "Apply the vision judge's verdicts to blur and notes".

### Task 4: Orchestrator, Series and placement at render

**Files:**
- Modify: `backend/pipeline/orchestrator.py`, `backend/pipeline/screen_text.py` (`compose_note_strips`)
- Test: `tests/test_orchestrator.py`, `tests/test_screen_text.py`

**Interfaces:**
- Consumes: `VisionJudge(settings.ollama_base_url, settings.vision_model)` and `.available()`; `scan_screen(..., judge=)`.
- Produces:
  - `PipelineOrchestrator._judge(settings) -> VisionJudge | None`: None when `settings.vision_judge` is off or `.available()` is false. The reason is kept for the status line either way.
  - `_scan_screen` passes the judge and appends `judge.message` to the job's finished step text.
  - The no-speech path in `prepare_video` (which calls `scan_screen(raw_path, [])` directly) passes the judge too, so text the judge rejects never becomes a subtitle.
  - `prepare_video(automatic=True)` now scans with notes (`with_notes=True`): Series get on-screen Thai.
  - `compose_note_strips` resolves `placement` for caption notes: `above` puts the image bottom at the text's top (`y_pct - h_pct/2`) minus a gap; `below` puts its top at the text's bottom plus a gap. If the result goes off the strip, use the in-place position.

- [ ] **Step 1:** Write these tests:
  - `test_series_prepare_now_stores_onscreen_thai`: `prepare_video(automatic=True)` with a mocked `scan_screen` returning one note stores that note, translated.
  - `test_judge_unavailable_is_reported_not_fatal`: `vision_judge=True` with a fake `available()` False. The job completes, and the final step text contains "Bỏ qua AI".
  - In `test_screen_text.py`, `test_placement_above_and_below_moves_the_note_and_falls_back_in_place`: a 40 px image, note `y_pct=0.5`, `h_pct=0.04` on a 1000 px strip. `above` gives the image bottom ≤ 480. `below` gives the image top ≥ 520. `above` with `y_pct=0.02` falls back to in place.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement as listed under Produces. Remove the old "Series publish unreviewed, so they get no machine-read notes" comment.
- [ ] **Step 4:** Run the whole suite: `.venv/bin/python -m pytest -q tests`. Expected: only the 3 known old failures (`test_lifespan_open_output_folder_and_spa_fallback`, `test_db_channel_video_segments_and_settings_roundtrip`, `test_thai_title_is_cleaned_limited_and_names_the_export`).
- [ ] **Step 5:** Commit: "Run the vision judge in every scan; Series get on-screen Thai".

### Task 5: Settings check endpoint and UI

**Files:**
- Modify: `backend/api/app.py`, `frontend/src/api.ts`, `frontend/src/pages/SettingsPage.tsx`, `frontend/src/components/BlurBoxPreview.tsx`, `frontend/dist/**` (rebuilt)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `VisionJudge.available()`, `.message`.
- Produces:
  - `GET /api/vision-judge/check` → `{"ok": bool, "message": str, "pull_command": "ollama pull <model>"}`.
  - `api.checkVisionJudge(): Promise<{ok: boolean; message: string; pull_command: string}>`.
  - `AppSettings` TS type gains `vision_judge: boolean`, `vision_model: string`. `ScreenNote`/`CaptionBox` TS types gain `role?`, `placement?`, `h_pct?`.

- [ ] **Step 1:** Write `test_vision_judge_check_reports_missing_model`: monkeypatch `VisionJudge.available` to return False with a message. The endpoint returns `ok: false` and `pull_command == "ollama pull qwen2.5vl:7b"`.
- [ ] **Step 2:** Run. Expected: FAIL (404).
- [ ] **Step 3:** Implement the endpoint. Then the UI:
  - In the AI section of Settings, below the Ollama model field: a checkbox "Dùng AI nhìn hình để phán đoán vùng chữ", a text field "Mô hình nhìn hình" (`vision_model`), and a "Kiểm tra" button. The button shows the message, and the pull command with a copy button when `ok` is false.
  - In the editor preview: blur areas and in-place Thai lines get `title` = role label (`caption` Phụ đề, `title` Tiêu đề, `label` Nhãn, `watermark` Watermark). The preview applies `placement` the same way as the export.
- [ ] **Step 4:** Run `tests/test_api.py::test_vision_judge_check_reports_missing_model` (expected PASS) and `cd frontend && npm run build` (expected "built"). Open Settings in Chromium against a local server and check the section renders with no page errors.
- [ ] **Step 5:** Commit backend, frontend `src` and `dist`: "Settings: vision judge toggle, model and check".

### Task 6: Real-video check

- [ ] **Step 1:** Here, with no Ollama: run `scan_screen` with a judge pointed at an unreachable URL on the owner's clip (`/tmp/.../chk2/cut.mp4`, 45 s). Expected: same boxes and notes as without a judge, and `message` starting "Bỏ qua AI".
- [ ] **Step 2:** Write a short note for the owner on what to test on their PC (`ollama pull qwen2.5vl:7b`, then rescan the two videos they sent) and what to look for. Report it in chat; it is not a repo file.
