# Nhạc Trung (phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "Nhạc Trung" page that searches Douyin over many music keywords for recent, liked live and AI music, lists landscape videos first, and downloads the chosen ones at best quality as 16:9 files named in Chinese.

**Architecture:** Douyin metadata parsing gains publish time, author and music. `Discovery` gains a many-keyword search in one browser. Pure naming/filtering logic lives in `backend/music.py`; `backend/music_service.py` keeps results and downloads in a `music_videos` table and runs searches and downloads in the background; `backend/api/music.py` exposes it; `frontend/src/pages/MusicPage.tsx` is the page.

**Tech Stack:** Python 3.12, FastAPI, SQLite, Playwright (Douyin), FFmpeg, React + TypeScript + Tailwind v4.

**Spec:** docs/superpowers/specs/2026-12-18-chinese-music-downloads-design.md (phase 1 only; phase 2 hot charts is a later plan)

## Global Constraints

- UI text Vietnamese; file names Chinese: `歌手 - 歌名（现场）.mp4`, `AI翻唱 - 孙燕姿 - 晴天.mp4`.
- Default keywords: 现场, 演唱会, live现场, 翻唱现场, 乐队现场, 音乐节, 热歌, 新歌, AI翻唱, AI歌曲, AI音乐.
- Defaults: days 7 (choices 7 or 30), min_likes 10000, min_duration_sec 60, max_duration_sec 900.
- Per run: at most 30 results per keyword; no new keyword starts after 600 s; one browser for the run.
- AI label is content based: title, hashtags or music mention AI. Keyword alone does not label.
- Landscape (width > height) downloaded untouched; portrait/square padded to 16:9 on a blurred copy.
- Files go to `export_dir(paths, settings) / "Nhạc Trung"`; name clashes get ` (2)`, ` (3)`.
- Downloaded videos hidden unless "Hiện cả video đã tải"; they stay hidden after the file is deleted.
- Find page and Nhạc Trung never use the Douyin browser at the same time (shared lock, wait).
- Shorts features unchanged: FindFilter, its 3-minute limit, Kho video contents.
- Backend tests: `.venv/bin/python -m pytest -q tests`; 3 known failures stay (test_api lifespan, test_db roundtrip, test_orchestrator thai title). Frontend: `cd frontend && npx tsc -b && npm run build`, commit `frontend/dist`.
- Commits end with the two trailer lines used on this branch (Co-Authored-By, Claude-Session).

## Review Focus

- Douyin ignores the publish-time/sort URL parameters: the app's own filter must still drop videos older than `days` (Task 4 test `test_old_videos_are_dropped_even_if_douyin_returns_them`).
- A title that is only hashtags/emoji, or a music title "原声"/"@某某创作的原声": the name falls back and is never empty (Task 2 `test_name_never_empty`).
- Names with `/ \ : * ? " < > |` or over-long titles must still save on Windows (Task 2 `test_name_is_a_safe_file_name`).
- Verification demanded mid-run keeps earlier keywords' results (Task 4 `test_verification_keeps_results_found_so_far`).
- One failed download does not stop the rest, and a `.part` file is not left as the final name (Task 4 `test_failed_download_marks_error_and_continues`).

---

### Task 1: Douyin metadata and many-keyword search

**Files:**
- Modify: `backend/models.py` (DouyinVideoMeta), `backend/providers/douyin/cookie_provider.py` (`parse_aweme_item`), `backend/providers/douyin/discovery.py`, `backend/finder.py` (`_search`)
- Test: `tests/test_music_search.py`

**Interfaces:**
- Produces: `DouyinVideoMeta` new fields `create_time: int = 0` (unix s), `author: str = ""`, `music_title: str = ""`, `music_author: str = ""`.
- Produces: `discovery.BROWSER_LOCK: threading.Lock` (module level).
- Produces: `Browser.search(keyword, limit=30, days=0)`; when `days` is 7 or 30 the URL adds `&publish_time={days}&sort_type=1`.
- Produces: `Discovery.search_many(keywords: list[str], days: int, limit: int = 30, budget_sec: float = 600, clock=time.monotonic) -> tuple[dict[str, list[DouyinVideoMeta]], list[str], str]` returning (results per keyword, keywords not searched, problem message). One `_browser()` for all keywords, holding `BROWSER_LOCK`. On `DouyinVerificationRequired` it stops and returns what it has with the message; on `DouyinFetchError` for one keyword it records the message and continues.

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_keeps_publish_time_author_and_music():
    meta = parse_aweme_item({"aweme_id": "1", "desc": "x", "create_time": 1766000000,
        "author": {"nickname": "周深"}, "music": {"title": "大鱼", "author": "周深"},
        "video": {"duration": 200000, "width": 1920, "height": 1080, "play_addr": {"url_list": ["https://a"]}}})
    assert (meta.create_time, meta.author, meta.music_title, meta.music_author) == (1766000000, "周深", "大鱼", "周深")

def test_search_many_uses_one_browser_and_keeps_results_on_verification(monkeypatch): ...
    # fake Browser: keyword "b" raises DouyinVerificationRequired("xác minh")
    # search_many(["a","b","c"], 7) -> ({"a": [...]} , ["b","c"], "xác minh"); _browser entered once

def test_search_many_stops_starting_keywords_after_budget(monkeypatch): ...
    # clock [0, 0, 700]: only "a" searched, not_searched == ["b", "c"]
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q tests/test_music_search.py` — Expected: FAIL (fields / method missing).
- [ ] **Step 3: Implement** the fields, parsing (`create_time`, `author.nickname`, `music.title`, `music.author`), `days` in `Browser.search`, `BROWSER_LOCK`, `search_many`; wrap `Finder._search`'s searching in `BROWSER_LOCK` (blocking acquire).
- [ ] **Step 4: Run** the new tests and `tests/test_finder*.py tests/test_discovery*.py` if present — Expected: PASS.
- [ ] **Step 5: Commit** `Music: Douyin publish time, author and music; many-keyword search in one browser`.

### Task 2: Naming and AI label

**Files:**
- Create: `backend/music.py`
- Test: `tests/test_music.py`

**Interfaces:**
- Produces: `is_ai(meta: DouyinVideoMeta) -> bool` — true when title or music title/author contains `AI` (case-insensitive, also ＡＩ and 人工智能).
- Produces: `music_name(meta: DouyinVideoMeta, keyword: str) -> str` — no extension.
- Produces: `safe_filename(name: str, limit: int = 80) -> str`, `unique_path(folder: Path, name: str) -> Path` (`.mp4`, ` (2)`…).

Naming rule: song = music title unless empty, "原声", or matches `创作的原声|的原声|original sound`; then song = cleaned title (remove `#话题`, `@某人`, emoji and symbols, collapse spaces, first 40 chars). Singer = music author (or the Douyin author when the song came from the title), omitted if empty or equal to song. Kind: `（演唱会现场）` if 演唱会 in title or keyword; else `（现场）` if any of 现场 / live / LIVE / 音乐节 / 乐队现场 in title or keyword; else nothing. AI: prefix `AI翻唱 - ` if 翻唱 or cover in title/keyword, else `AI歌曲 - `; AI names get no kind suffix.

- [ ] **Step 1: Write the failing tests**

```python
def test_live_song_named_singer_song_kind():
    assert music_name(meta(music_title="大鱼", music_author="周深", title="周深演唱会 #现场"), "演唱会") == "周深 - 大鱼（演唱会现场）"
def test_original_sound_falls_back_to_clean_title():
    assert music_name(meta(music_title="@小王创作的原声", author="小王", title="晴天 现场版 #周杰伦 @某人 🎤"), "现场") == "小王 - 晴天 现场版（现场）"
def test_ai_cover_prefix():
    m = meta(music_title="晴天", music_author="孙燕姿", title="AI孙燕姿翻唱《晴天》")
    assert is_ai(m) and music_name(m, "热歌") == "AI翻唱 - 孙燕姿 - 晴天"
def test_keyword_alone_does_not_make_ai():
    assert not is_ai(meta(title="现场版 好听", music_title="晴天"))
def test_name_never_empty():
    assert music_name(meta(title="#热歌 🎵", music_title="原声"), "热歌") != ""  # falls back to "抖音 {douyin_id}"
def test_name_is_a_safe_file_name():
    n = safe_filename('a/b\\c:d*e?f"g<h>i|j' + "长" * 200)
    assert not set('/\\:*?"<>|') & set(n) and len(n) <= 80
def test_unique_path_numbers_clashes(tmp_path):
    (tmp_path / "x.mp4").touch(); assert unique_path(tmp_path, "x").name == "x (2).mp4"
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q tests/test_music.py` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** in `backend/music.py`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `Music: Chinese file names and AI label`.

### Task 3: Portrait to 16:9

**Files:**
- Modify: `backend/pipeline/video.py`
- Test: `tests/test_music_video.py`

**Interfaces:**
- Produces: `pad_to_landscape(src: Path, dest: Path) -> Path` — output height = source height rounded to even (min 720), width = height × 16 / 9 rounded to even; background = source scaled to cover and `boxblur=20:2` (on a quarter-size copy, scaled back), foreground = source scaled to fit, centred; audio `-c:a copy`; codec from `_video_codec_args(w, h, use_hw)` with the same hardware-then-libx264 fallback `render_shorts_video` uses.

- [ ] **Step 1: Write the failing test** `test_portrait_becomes_16_9_with_audio(tmp_path)`: make a 2 s 360×640 lavfi testsrc + sine mp4, call `pad_to_landscape`, assert probed size (w, h) == (1280, 720) and an audio stream exists. Skip if no ffmpeg.
- [ ] **Step 2: Run** — Expected: FAIL (function missing).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `Music: pad portrait videos to 16:9 on a blurred copy`.

### Task 4: Music service (results, filter, run, downloads)

**Files:**
- Create: `backend/music_service.py`
- Modify: `backend/db.py` (table)
- Test: `tests/test_music_service.py`

**Interfaces:**
- Consumes: Task 1 `search_many`, Task 2 `is_ai`, `music_name`, `safe_filename`, `unique_path`, Task 3 `pad_to_landscape`, `export_dir`, `Discovery.download(douyin_id, dest)`, orchestrator `WorkQueue.turn` (from `PipelineOrchestrator.queue`) around `pad_to_landscape`.
- Produces: table `music_videos(douyin_id TEXT PRIMARY KEY, meta TEXT, keyword TEXT, name TEXT, found_at REAL, status TEXT DEFAULT 'new', path TEXT DEFAULT '', error TEXT DEFAULT '', width INTEGER DEFAULT 0, height INTEGER DEFAULT 0)`; status in new / queued / downloading / converting / done / error.
- Produces: `MusicFilter(BaseModel)`: `keywords: list[str]` (default list), `days: Literal[7, 30] = 7`, `min_likes: int = 10000`, `min_duration_sec: int = 60`, `max_duration_sec: int = 900`.
- Produces: `MusicItem(BaseModel)`: douyin_id, name, title, author, cover_url, likes, duration_sec, width, height, create_time, ai, landscape, status, path, error.
- Produces: `MusicStatus(BaseModel)`: filter, scanning, downloading, message, needs_verification, items: list[MusicItem], folder: str.
- Produces: `class MusicService(db, paths, studio, queue, now=time.time)` with `filter()`, `save(flt)`, `status(show_downloaded: bool = False, ai: Literal["all","no","only"] = "all")`, `run(interactive=False)`, `download(ids: list[str], names: dict[str, str])`, `folder() -> Path`.

Rules: `run` keeps a found video when `create_time >= now - days*86400` (unknown 0 kept), likes ≥ min, duration within range; upserts it (name computed once, not overwritten if the user edited it); message `"Có {n} video. Loại: {a} quá cũ, {b} ít like, {c} không hợp độ dài, {d} đã tải."` plus problems and `"Chưa tìm: …"` for not-searched keywords; `needs_verification` when the problem came from verification. `status` sorts landscape first, then likes desc; hides done unless asked. `download` processes ids one at a time: status downloading → `Discovery.download` to `tmp/<id>.mp4` → if not landscape, converting via `pad_to_landscape` inside the queue turn → move to `unique_path(folder, safe_filename(name))` → done with path, real width/height probed; any exception → error with message, continue.

- [ ] **Step 1: Write the failing tests** (fake studio.source returning a fake Discovery):
  - `test_run_filters_and_reports_counts` — 4 metas (ok, 10-day-old with days 7, 500 likes, 20 s) → one item; message contains "1 quá cũ", "1 ít like", "1 không hợp độ dài".
  - `test_old_videos_are_dropped_even_if_douyin_returns_them`.
  - `test_landscape_first_then_likes` — items order by (not landscape, -likes).
  - `test_verification_keeps_results_found_so_far` — search_many returns ({"现场": [ok]}, ["AI翻唱"], "Douyin yêu cầu xác minh") → item kept, needs_verification True, message has "Chưa tìm: AI翻唱".
  - `test_edited_name_survives_a_new_run`.
  - `test_download_moves_landscape_and_pads_portrait(tmp_path)` — fake download writes bytes; pad_to_landscape patched; landscape file content unchanged at `Nhạc Trung/<name>.mp4`; portrait went through pad; both status done; done items hidden by default, shown with `show_downloaded=True`.
  - `test_failed_download_marks_error_and_continues` — first id raises → error, second done, no `.part`/tmp left in the folder.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** (`_lock` for runs like Finder; a second lock for downloads).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `Music: search, filter and download service`.

### Task 5: API

**Files:**
- Create: `backend/api/music.py`
- Modify: `backend/api/app.py` (create `MusicService(db, paths, studio, orchestrator.queue)`, include router)
- Test: `tests/test_music_api.py`

**Interfaces:**
- Produces routes under `/api/music`: `GET ?show_downloaded=&ai=` → MusicStatus; `PUT` MusicFilter → MusicStatus; `POST /run {interactive}` → `{started}` (409 "Đang tìm, vui lòng chờ." when scanning, 400 "Thêm ít nhất một từ khoá." when no keywords); `POST /download {ids, names}` → `{started}` (background); `PATCH /{douyin_id} {name}` → MusicItem; `POST /open-folder` → `{path}` (same opener as the existing open-output-folder route).

- [ ] **Step 1: Write the failing tests** with FastAPI TestClient and a fake service: each route's status code and body shape, the 409 and 400 cases.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new tests and the full suite — Expected: PASS except the 3 known failures.
- [ ] **Step 5: Commit** `Music: API`.

### Task 6: Page "Nhạc Trung"

**Files:**
- Create: `frontend/src/pages/MusicPage.tsx`
- Modify: `frontend/src/api.ts` (types `MusicFilter`, `MusicItem`, `MusicStatus`; `getMusic`, `saveMusic`, `runMusic`, `downloadMusic`, `renameMusic`, `openMusicFolder`), `frontend/src/App.tsx` (sidebar item `{ key: 'music', label: 'Nhạc Trung', hint: 'Live & AI, 16:9', icon: Music2 }` in "Lấy video", after Series)
- Test: build + Playwright screenshot against the UI test server

**Interfaces:**
- Consumes: Task 5 routes.

Page: keyword chips (remove ×, add by Enter), 7/30 days toggle, min likes, length range (minutes), "Tìm ngay", "Tìm thủ công (xác minh Douyin)", run message; filter row Tất cả / Không AI / Chỉ AI and "Hiện cả video đã tải"; grid (same card language as Kho video, 16:9 thumbnail) with checkbox, editable Chinese name (saved on blur via PATCH), badges: resolution label from the shorter side (≥2160 "4K", ≥1440 "2K", ≥1080 "1080p", else "{h}p"), "Ngang" or "Dọc → 16:9", "AI", length, likes, publish date (dd/mm), status (Đang tải / Đang chuyển 16:9 / Đã tải / Lỗi + message); bottom bar "Tải về N video" and "Mở thư mục". Poll every 2 s while scanning or downloading.

- [ ] **Step 1:** Implement; `cd frontend && npx tsc -b && npm run build` — Expected: no errors.
- [ ] **Step 2:** Seed a few music rows into the UI test data, run the UI test server and screenshot the page at 1280×820; check names, badges and order.
- [ ] **Step 3: Commit** `Music: Nhạc Trung page` including `frontend/dist`.
