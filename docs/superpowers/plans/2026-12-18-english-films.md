# Phim (English AI short films) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "Phim" sidebar entry for AI short films: Phim bộ (collections exported by episode) and Phim lẻ (searched single films sent to Kho video), all with English subtitles, beside the unchanged Thai path.

**Architecture:** Each video carries `subtitle_lang` (`th`/`en`); translation, its checks, the vision judge prompt, titles and file names read it. Phim bộ is a second `Studio` over the Series tables with `lang="en"` (own state keys, own channel, own per-day count), sharing the one worker lock. Phim lẻ is a small search service like Nhạc Trung that adds videos to Kho video as English.

**Tech Stack:** Python 3.12, FastAPI, SQLite, pytest; React + TypeScript + Vite (`frontend/dist` committed).

**Spec:** `docs/superpowers/specs/2026-12-18-english-films-design.md`

## Global Constraints

- Thai behaviour, speed and output names stay exactly as today; every existing test still passes unchanged except where a task says to edit it.
- `subtitle_lang` values are `"th"` and `"en"`; every existing row and every non-Phim source is `"th"`.
- A video or collection belongs to one language; it is never switched. Refusal copy: `Đã có trong Kho video (tiếng Thái).`, `Đã có trong Series (tiếng Thái).`, `Đã có trong Phim (tiếng Anh).`
- Internal field names `th_text` / `th_title` are reused for English text; no rename.
- Ollama is not changed; translation for English goes through the same providers with an English target.
- Export folder for films: `<export_dir>/Phim/<series title>/Ep NN - <episode title>.mp4` and Phim lẻ through the normal Kho video export (named by its English title).
- Phim lẻ default keywords: `AI短剧, AI短片, AI电影, AI漫剧, AI动画短片`.
- Commit trailer on every commit:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01HiXmcXW6TnqAs3faZqaFbC`.
- Backend tests: `.venv/bin/python -m pytest -q tests` (3 known pre-existing failures: test_api lifespan, test_db roundtrip, test_orchestrator thai title).

## Review Focus

1. A Phim bộ episode lands in Kho video's library: the auto-edit lane must not also pick it (its `source_<id>` checkpoint stays unprefixed) — test in Task 4.
2. The Thai Series page and worker never list or export an English collection, and the reverse — test in Task 4.
3. A Thai video added from Phim lẻ is refused, and an English line that Google fallback "fixes" is English, not Thai — tests in Tasks 2 and 6.
4. A translator line left in Chinese never reaches an English subtitle, and English wraps only at spaces — test in Task 3.
5. A series title with `/:*?` or no translation, a name collision, or a failed copy into `Phim/` leaves a sane name and no partial file — test in Task 4.

---

### Task 1: The video's language

**Files:**
- Modify: `backend/models.py`, `backend/db.py`
- Test: `tests/test_film_lang.py`

**Interfaces:**
- Produces: `Video.subtitle_lang: Literal["th", "en"] = "th"`; `Database.upsert_video(video, channel_id=None, lang: str = "th") -> int` (language set on insert only, never changed by a later upsert); `Database.video_lang(douyin_id: str) -> str | None` (`None` when not in `videos`).

- [ ] **Step 1: Write the failing tests**

```python
def test_new_video_is_thai_and_keeps_its_language(tmp_path):
    db = _db(tmp_path)
    vid = db.upsert_video(DouyinVideoMeta(douyin_id="1", title="t", like_count=1, duration_sec=1), lang="en")
    assert db.get_video(vid).subtitle_lang == "en" and db.video_lang("1") == "en"
    db.upsert_video(DouyinVideoMeta(douyin_id="1", title="t2", like_count=2, duration_sec=1))
    assert db.get_video(vid).subtitle_lang == "en"
    assert db.video_lang("2") is None

def test_existing_database_gets_thai(tmp_path):
    # create the old schema without the column, insert one row, then init_db()
    ...
    assert db.get_video(vid).subtitle_lang == "th"
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q tests/test_film_lang.py` — Expected: FAIL (unexpected keyword `lang`).
- [ ] **Step 3: Implement**: column `("subtitle_lang", "TEXT NOT NULL DEFAULT 'th'")` in the `ALTER TABLE` list; insert it in `upsert_video` (not in the `DO UPDATE` part); map it in `_row_to_video`; add `video_lang`. Add `subtitle_lang` to the frontend `Video` type in `frontend/src/api.ts`.
- [ ] **Step 4: Run** the test file and `tests/test_db.py` — Expected: PASS (except the known roundtrip failure).
- [ ] **Step 5: Commit** `Phim: each video carries its subtitle language`.

### Task 2: Translation by language

**Files:**
- Modify: `backend/providers/ai/translate.py`, `backend/providers/ai/local.py`, `backend/providers/ai/__init__.py`
- Test: `tests/test_film_translate.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `get_translation_provider(settings, lang: str = "th") -> TranslationProvider`; every provider class takes `lang: str = "th"` in its constructor; `is_translation(seg: Segment, lang: str) -> bool` in `translate.py` (the existing `_is_thai_translation` is `is_translation(seg, "th")`); `translate_text(text, lang: str = "th")` in `local.py`.

- [ ] **Step 1: Write the failing tests**

```python
def test_english_prompt_and_check():
    assert "English" in llm_prompt("en") and "Thai" not in llm_prompt("en")
    assert llm_prompt("th") == _LLM_SYSTEM_PROMPT            # Thai unchanged
    ok = Segment(index=0, start_sec=0, end_sec=1, zh_text="你好", th_text="Hello there")
    assert is_translation(ok, "en")
    assert not is_translation(ok.model_copy(update={"th_text": "你好"}), "en")
    assert not is_translation(ok.model_copy(update={"th_text": "สวัสดี"}), "en")

def test_english_retry_uses_google_with_english_target(monkeypatch):
    targets = []
    monkeypatch.setattr(translate, "_translate_via_gtx",
                        lambda text, timeout=20.0, source="zh-CN", target="th": targets.append(target) or "Hi")
    bad = [Segment(index=0, start_sec=0, end_sec=1, zh_text="你好", th_text="你好")]
    out = translate._translate_in_llm_batches(bad, lambda batch: json.dumps(
        [{"index": 0, "th_text": "你好"}]), lang="en")
    assert out[0].th_text == "Hi" and set(targets) == {"en"}

def test_provider_gets_the_language():
    s = AppSettings(translation_provider="ollama")
    assert get_translation_provider(s, "en").lang == "en"
    assert get_translation_provider(s).lang == "th"
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q tests/test_film_translate.py` — Expected: FAIL (`llm_prompt` missing).
- [ ] **Step 3: Implement**
  - `llm_prompt(lang) -> str`: `th` returns the current prompt unchanged; `en` asks for natural spoken English subtitles for a short film's dialogue, keeps names and numbers, no trailing period, same JSON shape with the key `th_text`.
  - `is_translation(seg, "en")`: source without Han passes; else no Han and at least one Latin letter, and no Thai script.
  - Thread `lang` through `_translate_in_llm_batches(..., lang="th")`, `_retranslate_untranslated`, `FreeGoogleTranslator(lang)` (gtx `target="en"`, deep-translator `target="en"`), Gemini/OpenAI/Ollama (`llm_prompt(self.lang)`).
  - `local.py`: for `en` the Hunyuan instruction is `将以下文本翻译为英语，注意只需要输出翻译后的结果，不要额外解释：`, no Thai glossary or currency rule; the check is Latin letters present and no Han.
- [ ] **Step 4: Run** the new file plus `tests/test_ai_providers.py` — Expected: PASS.
- [ ] **Step 5: Commit** `Phim: translation with an English target`.

### Task 3: The pipeline reads the language

**Files:**
- Modify: `backend/pipeline/orchestrator.py`, `backend/pipeline/vision_judge.py`
- Test: `tests/test_film_pipeline.py`

**Interfaces:**
- Consumes: Task 1 `Video.subtitle_lang`; Task 2 `get_translation_provider(settings, lang)`.
- Produces: `PipelineOrchestrator._translator(settings, lang) -> TranslationProvider` (calls `get_translation_provider(settings)` for `th` so existing test doubles keep working, `get_translation_provider(settings, "en")` for `en`); `PipelineOrchestrator.ensure_title(video_id: int) -> str` (public wrapper of `_ensure_thai_title`, returns the stored title); `LANG_SUFFIX = {"th": "thai", "en": "en"}`; `VisionJudge(base_url, model, ..., lang: str = "th")`, `vision_judge.prompt_for(lang) -> str`.

- [ ] **Step 1: Write the failing tests**

```python
def test_english_video_translates_titles_and_notes_in_english(tmp_path, monkeypatch):
    # video upserted with lang="en"; get_translation_provider patched as lambda s, lang="th": record lang
    ...
    assert langs == ["en", "en"]          # segments and title
    assert orch._output_stem(vid).endswith("_en") or saved.th_title in orch._output_stem(vid)

def test_automatic_english_export_is_named_en(...):
    ...  # render_video(automatic=True) for an en video writes outputs/<id>_en.mp4

def test_chinese_left_in_english_line_is_not_drawn_and_english_wraps_at_spaces():
    lines = balanced_thai_lines("I will never leave you again tonight", lambda t: len(t) * 10, 200)
    assert all(not l.startswith(" ") for l in lines) and " ".join(lines) == "I will never leave you again tonight"
    # render_video with th_text "Hello 你好" drops that line (existing _HAN rule) for an en video

def test_judge_prompt_for_english_is_a_film():
    assert "Thai" not in prompt_for("en") and "film" in prompt_for("en")
    assert prompt_for("th") == PROMPT
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q tests/test_film_pipeline.py` — Expected: FAIL.
- [ ] **Step 3: Implement**: every `get_translation_provider(settings)` call in the orchestrator goes through `self._translator(settings, video.subtitle_lang)`; `_judge(settings, lang)` passes `lang` to `VisionJudge`; automatic stem and fallback stem use `LANG_SUFFIX`; the progress step reads `phụ đề tiếng Anh` for `en`. `prompt_for("en")`: same rules, "a Chinese AI short film being subtitled in English", "an English-speaking viewer", placement over faces/action. If the wrap test shows `newmm` splitting Latin words, wrap `en` on spaces in `balanced_thai_lines` (one branch, same balancing).
- [ ] **Step 4: Run** the new file, `tests/test_orchestrator.py`, `tests/test_vision_judge.py`, `tests/test_subtitles.py` — Expected: PASS except the known title failure.
- [ ] **Step 5: Commit** `Phim: pipeline follows the video's language`.

### Task 4: Series core for English (Phim bộ)

**Files:**
- Modify: `backend/series.py`, `backend/automation.py`
- Create: `backend/files.py`
- Test: `tests/test_film_series.py`

**Interfaces:**
- Consumes: Task 1 `upsert_video(..., lang)`; Task 3 `ensure_title`, `LANG_SUFFIX`; `backend.music.safe_filename`, `unique_path`.
- Produces:
  - `mixes` gains `lang TEXT NOT NULL DEFAULT 'th'` and `display_title TEXT NOT NULL DEFAULT ''`.
  - `SeriesStore.register(item, lang="th")` raises `ValueError` with the Global Constraints refusal when the mix exists in the other language; `catalogue(channel, lang=None)`; `next_episode(channel, day, per_day=10, lang=None)`; `rename(mix, title)`.
  - `Studio(db, paths, pipeline, lang="th", translate_title=None)`: `channel` = `LOCAL` or `"local-en"`; state keys `enabled, message, scan_message, retry_at, last_scan, seed_index, per_day` are prefixed `en_` for English via `Studio.get(key, default="")` and `Studio.put(**values)`; `rendered_<id>` and `source_<id>` stay unprefixed. `status()` adds `per_day` and lists only its language's mixes with `display_title`.
  - `place(src: Path, dest: Path) -> None` in `backend/files.py`: copy to `dest.name + ".part"` then `os.replace`; on failure the `.part` is removed.
- [ ] **Step 1: Write the failing tests**

```python
def test_english_studio_sees_only_english_collections(tmp_path): ...
    # register mix "1" th via Studio("th"), mix "2" via Studio("en"); each catalogue/status lists one
def test_same_collection_cannot_join_the_other_language(tmp_path): ...
    # Studio("en").store.register(item_of_mix_1, "en") -> ValueError "Đã có trong Series (tiếng Thái)."
def test_english_state_is_separate(tmp_path): ...
    # en.put(enabled="1"); th.get("enabled") == ""; per_day defaults to "10"
def test_english_episode_goes_to_phim_folder(tmp_path, monkeypatch): ...
    # process() with fake pipeline writing outputs/<id>_en.mp4 -> export_dir/Phim/<title>/Ep 01 - <ep title>.mp4
    # display_title "A/B: C?" becomes a safe folder; missing title falls back to "Ep 01"
def test_failed_copy_leaves_no_partial(tmp_path, monkeypatch): ...  # place() with copyfile raising
def test_film_episode_is_not_taken_by_auto_edit(tmp_path): ...
    # after Studio("en").process registers the source, auto_edit.next_new(db, studio_th) skips it
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest -q tests/test_film_series.py` — Expected: FAIL.
- [ ] **Step 3: Implement**: English `register` sets `display_title` from `translate_title(title)` (default: the English translator on one segment; on failure keep the Chinese title). `Studio.process` for `en`: upsert with `lang="en"`, output `outputs/<id>_en.mp4`, then `ensure_title(video.id)` and `place()` into `Phim/<safe display_title>/Ep NN - <safe title>.mp4` via `unique_path`; returns the final path. `tick()` uses the shared `worker` lock, `self.get("enabled")`, `per_day`. Discovery lock name `discovery` / `discovery-en`.
- [ ] **Step 4: Run** the new file and `tests/test_series.py`, `tests/test_auto_edit.py` — Expected: PASS.
- [ ] **Step 5: Commit** `Phim: Series core with an English line`.

### Task 5: Phim bộ API and worker

**Files:**
- Modify: `backend/api/series.py`, `backend/api/app.py`
- Test: `tests/test_film_api.py`

**Interfaces:**
- Consumes: Task 4 `Studio(lang)`, `get/put`, `rename`.
- Produces: `routes(studio, prefix="/api/series")`; mounted twice: `/api/series` (Thai) and `/api/films/series` (English). New endpoints on both: `PUT {prefix}/per-day` body `{"per_day": 1..50}`; `PATCH {prefix}/{mix}` body `{"title": str}` (non-empty, 404 `Không tìm thấy bộ.`). `worker(studio, scan)`: English runs only the tick loop (no 6-hour discovery). `_work_in_progress` also counts a running English tick.
- [ ] **Step 1: Write the failing tests**: per-day saved and returned by status; rename shows in status; `/api/series` never lists the English mix; `/api/films/series/discover` registers as English (fake source).
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**; all `store.set/state` uses in `api/series.py` go through `studio.put/get`.
- [ ] **Step 4: Run** the new file and `tests/test_api.py` — Expected: PASS except the known lifespan failure.
- [ ] **Step 5: Commit** `Phim: Phim bộ routes and worker`.

### Task 6: Phim lẻ search and "Đưa vào Kho video"

**Files:**
- Create: `backend/film_service.py`, `backend/api/films.py`
- Modify: `backend/api/app.py`
- Test: `tests/test_film_service.py`

**Interfaces:**
- Consumes: Task 1 `upsert_video(lang)`, `video_lang`; `Discovery.search_many`; `Database.restore_video`.
- Produces: `FilmFilter(keywords=[AI短剧, AI短片, AI电影, AI漫剧, AI动画短片], days: Literal[7, 30] = 30, min_likes=5000, min_duration_sec=60, max_duration_sec=1200)`; `FilmItem` (douyin_id, title, author, cover_url, likes, duration_sec, width, height, create_time, landscape, added: bool); `FilmService(db, studio, now=time.time)` with `filter()`, `save()`, `status(show_added=False)`, `run(interactive=False)`, `add(ids) -> {"added": [ids], "refused": {id: message}}`; table `film_videos(douyin_id PK, meta, keyword, found_at, added INTEGER DEFAULT 0)`; routes `GET/PUT /api/films`, `POST /api/films/run` (409/400 as Nhạc Trung), `POST /api/films/add`.
- [ ] **Step 1: Write the failing tests**: filter counts message as Nhạc Trung; `add` on a new id creates an `en` video in Kho video; `add` on a Thai library video is refused with `Đã có trong Kho video (tiếng Thái).` and stays Thai; added items are hidden unless `show_added`; today's filter hides stale rows.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** following `MusicService` (same `_reject`, same message, same browser lock through `search_many`); `add` restores a previously deleted id before upserting.
- [ ] **Step 4: Run** the new file — Expected: PASS.
- [ ] **Step 5: Commit** `Phim: Phim lẻ search into Kho video`.

### Task 7: Phim page and English labels

**Files:**
- Create: `frontend/src/pages/FilmsPage.tsx`
- Modify: `frontend/src/App.tsx`, `frontend/src/api.ts`, `frontend/src/pages/SeriesPage.tsx`, `frontend/src/pages/FeedPage.tsx`, `frontend/src/pages/EditorPage.tsx`, `frontend/dist`
- Test: `npx tsc --noEmit`, `npm run build`, Playwright screenshot with seeded rows

**Interfaces:**
- Consumes: Task 5 and Task 6 routes.
- Produces: sidebar item `{ key: 'films', label: 'Phim', hint: 'Phim AI, sub Anh', icon: Clapperboard }` after Nhạc Trung; `SeriesPage({ base = '/api/series', english = false })` (English: per-day input, editable display title, copy says tiếng Anh); `FilmsPage` with two tabs `Phim bộ` (SeriesPage english) and `Phim lẻ` (Nhạc Trung-like grid, bottom bar `Đưa vào Kho video (N)`, refusals shown per card); `langLabel(video) -> 'Thái' | 'Anh'` used for every subtitle-language word in FeedPage/EditorPage, and an `EN` badge on English cards.
- [ ] **Step 1**: types and api calls; **Step 2**: pages; **Step 3**: `npx tsc --noEmit` and `npm run build` pass; **Step 4**: screenshot shows both tabs, an EN card in Kho video and "Tiếng Anh" in the editor; **Step 5: Commit** `Phim: page and English labels` with `frontend/dist`.

### Task 8: Paste one video link in Nhạc Trung and Phim

Added mid-run at the user's request: "với mục nhạc và phim cũng thêm mục dán video lẻ".

**Files:**
- Modify: `backend/music_service.py`, `backend/api/music.py`, `backend/film_service.py`, `backend/api/films.py`, `frontend/src/api.ts`, `frontend/src/pages/MusicPage.tsx`, `frontend/src/pages/FilmsPage.tsx`, `frontend/dist`
- Test: `tests/test_music_service.py`, `tests/test_film_service.py`

**Interfaces:**
- Consumes: the cookie provider's `fetch_single_video(url) -> DouyinVideoMeta` (resolves short `v.douyin.com` links and full links); Task 6 `FilmService.add`.
- Produces: `MusicService.add_link(url: str) -> MusicItem` (fetches the video, stores it as a card with its Chinese name whatever the filter says, status `new`; a done video stays done); `POST /api/music/link {"url"}` (400 with the error text on a bad link); `FilmService.add_link(url: str) -> {"added": [id]} | {"refused": {id: msg}}` (fetch, then the same path as `add`); `POST /api/films/link {"url"}`. A paste box with an "Thêm" button on the Nhạc Trung page and on the Phim lẻ tab.

- [ ] **Step 1: Write the failing tests**: a pasted link becomes a card even when it fails the filter (too old, few likes); a pasted Thai library video is refused in Phim; a pasted new video lands in Kho video as `en`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**; pasted cards are kept by `status()` even when today's filter rejects them (a `pasted INTEGER DEFAULT 0` column).
- [ ] **Step 4: Run** the music and film tests, `npx tsc --noEmit`, `npm run build` — Expected: PASS.
- [ ] **Step 5: Commit** `Nhạc Trung, Phim: paste one video link`.

### Task 9: Nhạc Trung download progress and faster 4K

Added mid-run at the user's request: "Tối ưu đường truyền của tải video nhạc, 4k tải quá lâu, không có status bar theo dõi % cũng như tốc độ".

**Files:**
- Modify: `backend/douyin/cookie_provider.py`, `backend/music_service.py`, `frontend/src/api.ts`, `frontend/src/pages/MusicPage.tsx`, `frontend/dist`
- Test: `tests/test_fast_download.py`, `tests/test_music_service.py`

**Interfaces:**
- Produces: files of 100 MB or more download over 16 connections in 4 MB pieces; `MusicItem.downloaded_bytes`, `total_bytes`, `speed_bps` (in memory, while downloading); a progress bar per card with %, MB/s and MB downloaded/total.

- [ ] **Step 1**: failing tests (big file uses 16 workers and 4 MB pieces; status shows bytes while downloading); **Step 2**: FAIL; **Step 3**: implement; **Step 4**: PASS; **Step 5: Commit**.
