# Local vision judge for on-screen text — design

## Why

Douyin videos come from many channels, each placing text its own way: step captions, titles, small side
labels, stacked ingredient lists, packaging, watermarks. OCR finds Chinese text reliably and boxes it
precisely, but rules alone cannot tell what each piece of text *is*. So videos still come out with blur
in the wrong places (a leaf or a pattern read as text), Thai that covers the food or a hand, or text that
did not need translating. The owner wants a local AI on their own PC that judges this, for any channel,
without per-channel setup.

Owner's machine: Windows, RTX 3060 Ti 8 GB, Ollama already installed and running `qwen2.5:7b` for translation.

## Goals

- For every text track OCR finds (see `screen_text.text_tracks`), a local vision model decides:
  - **role**: caption, title, label (sign, packaging, ingredient list), watermark, not_text (misread);
  - **blur**: yes or no;
  - **translate**: yes or no (said-aloud text stays blur-only as today; the judge may also skip
    decorative or brand text);
  - **placement** of the Thai: in place, or moved above or below so it does not cover a hand,
    a face or the food.
- Works on any channel with no per-channel setup and no training data.
- Runs for editor videos and for unreviewed Series exports. **Owner's decision:** Series exports now get
  the Thai of on-screen text too (judge + translation), replacing today's rule that Series get blur only
  (`prepare_video(automatic=True)` → `_scan_screen(with_notes=False)`). Accepted cost: about 1–2 minutes
  more per episode, and no human review before export.
- Shows its verdicts in the editor: each blur area and each Thai line carries the role the AI gave it.

## Non-goals

- Learning from the owner's corrections (approach B). That is the next project, brainstormed separately.
- Removing text by inpainting (approach C, dropped).
- Replacing OCR. OCR keeps finding and boxing text; the vision model only judges what OCR found.

## Anti-goals

- An export that hangs or fails because Ollama is off or the model is missing. Without the judge, the
  app behaves exactly as today (the rule-based version: blur every Chinese text, Thai in place) and shows
  one line saying the judge was skipped and why.
- Chinese left showing because the judge said "no blur" to a real caption. When the judge and the rules
  disagree on blur, blur wins unless the judge says `not_text` or `watermark` with confidence.
- A judge so slow it doubles export time. Target: about 1–2 minutes extra per video on the owner's GPU.

## Constraints

- Ollama HTTP API at the configured `ollama_base_url` (default `http://127.0.0.1:11434`), `/api/chat` with
  base64 images and a JSON schema in `format`.
- Model: `qwen2.5vl:7b` (about 6 GB, fits 8 GB VRAM). Ollama unloads the translation model to load it and
  back, so judging and translating run one after the other, never together.
- Vision models place things roughly, not to the pixel. Box geometry always comes from OCR.
- Must run on Windows and macOS, inside the PyInstaller EXE (plain HTTP via `httpx`, no new native deps).

## Approaches considered

- **A. Vision model as judge over OCR boxes (chosen).** Flexible for any channel, no data needed, uses
  the owner's Ollama. Costs time per video and about 6 GB download.
- **B. Learn from the owner's corrections.** Needs an editor for boxes and placement, and data before it
  is good. Chosen as the follow-up, to fix what A gets wrong.
- **C. Dedicated detection plus inpainting model.** Best-looking removal but heavy, GPU-bound, and no help
  with placing the Thai. Dropped by the owner.

## How it works

1. **Scan** as today: sample frames, OCR, build tracks (`text_tracks`).
2. **Pick frames to judge**: for each track, the sample where it scores best. Merge tracks that share a
   frame, so each judged frame covers several tracks. Cap at 30 frames per video, choosing the frames
   that cover the most track time.
3. **Mark the frame**: downscale so the long side is at most 1280 px. Draw each track's box as a coloured
   rectangle with a large number (set-of-marks), so the model can refer to boxes by number.
4. **Ask** the model, one frame per request, for a JSON array: one item per number with `role`, `blur`,
   `translate`, `placement` (`in_place`, `above`, `below`) and `confidence` (0–1). The prompt states the
   video is a Chinese short being subtitled in Thai, and what each role means. Temperature 0.
5. **Apply** verdicts to the track, then build boxes and notes as today:
   - `not_text` or `watermark` with confidence ≥ 0.7: no blur, no note.
   - otherwise blur (blur wins on disagreement).
   - `translate: false`: no note.
   - `placement`: move the note's centre to just above the track's box top or just below its bottom,
     clamped to the frame; `in_place` keeps today's behaviour.
   - Tracks the judge never saw (more than 30 frames' worth) keep the rule-based outcome.
6. **Store** the verdict on the saved data: `CaptionBox.role` and `ScreenNote.role` (strings, default
   empty for old data), so the editor can label them and approach B can learn from them later.

## Settings and editor

- Settings, AI section: "Dùng AI nhìn hình để phán đoán vùng chữ" (on by default when the model is
  installed), the model name (default `qwen2.5vl:7b`), and a "Kiểm tra" button that says whether Ollama
  answers and the model is pulled, with the `ollama pull` command to copy if not.
- Editor: each blur area and Thai line in the preview shows a small role tag on hover (Phụ đề / Tiêu đề /
  Nhãn / Watermark). The scan status line says "AI đã phán đoán N vùng chữ" or why it was skipped.

## Calls made after review (designer's calls, owner to check)

- **Where the judge runs:** inside `scan_screen`'s caller wherever a scan happens (prepare, "Quét lại chữ
  trên hình", and the export-time rescan), with the same timeouts and fallback. A scan with the judge
  skipped is never an error.
- **Videos with no speech:** the judge runs before their on-screen text becomes subtitles (the scan already
  happens before translation in that path), so titles, brand text and misreads it rejects never become
  subtitles. Order: OCR → judge (vision model) → translate (text model): one model swap per video.
- **Placement is an intent, resolved at render:** stored as `ScreenNote.placement` (`in_place` default,
  `above`, `below`). The renderer applies it in the plain in-frame layout, then its existing rule still
  moves low notes above the speech subtitle. A moved note that would not fit falls back to in place
  instead of being dropped. The 9:16 fill layout ignores placement as today.
- **On by default, checked live:** the setting is a plain toggle, on by default. Each scan asks Ollama
  (`/api/tags`) whether the model is there; if not, the scan runs without the judge and says so.

## Left to the builder

- Exact prompt wording and JSON schema field names.
- Colours and font of the marks drawn on frames.
- How "above / below" picks its offset (a line's height is a sensible gap).
- Timeouts (a frame that takes over 60 s is treated as unjudged) and how progress is reported in the job.
- Tests: fake the Ollama endpoint; check the apply rules on hand-made tracks, the fallback when Ollama is
  down, and that old saved data without `role` still loads.
