# Nhạc Trung: find and download hot Chinese live and AI music, 16:9

## Intent

The user mostly posts Chinese music videos, above all live shows and live singing, plus AI music.
They want a small separate branch of the app that finds what is hot on Douyin right now, downloads it
at the best quality Douyin has, as 16:9, and names each file in Chinese so it is ready to post. No
Thai subtitles, no blur, no speech recognition: a clean file is the product.

## Goals

- Search Douyin automatically over a broad, editable keyword list (live, concert, cover, music
  festival, hot/new songs, AI covers and AI songs), merging and de-duplicating results.
- Favour what is hot recently: published within the last 7 or 30 days (user picks), most liked first.
- Mark videos that came from AI keywords with an "AI" label.
- Landscape videos first and downloaded untouched at the highest resolution and bitrate offered;
  portrait (and square) videos listed after them and, when chosen, converted to 16:9 on download.
- Name every file in Chinese: `歌手 - 歌名（现场）.mp4`, editable before download.
- Later (phase 2): also search the songs on Douyin's hot music charts.

## Non-goals

- Thai subtitles, translation, blur, the review/export pipeline: none of it runs on these files.
- Uploading anywhere. A cover image or text file of the title (offered, declined).
- Following channels for music (possible later, not now).
- Resolution above what the uploader posted (no upscaling).

## Anti-goals

- Breaking or slowing the existing Shorts features: the Find page, its filters and its 3-minute
  limit stay as they are; music videos do not appear in Kho video.
- A chart source failing must not take keyword search down with it (why phase 2 is separate).
- Re-encoding landscape originals: a landscape file is the bytes Douyin served.

## Decisions made with the user

- Branch placement: a new sidebar item **"Nhạc Trung"** in the "Lấy video" group.
- How videos are chosen: automatic search over many keywords; the user ticks results and presses
  "Tải về". (Pasting links was offered as an option; the user chose search.)
- 16:9 handling: option 3. Landscape first, untouched; portrait/square last, converted only when
  downloaded, centred on a blurred copy of itself filling the 16:9 frame.
- Naming: Chinese, `歌手 - 歌名（loại）.mp4`, e.g. `周深 - 大鱼（演唱会现场）.mp4`,
  `AI翻唱 - 孙燕姿 - 晴天.mp4`; editable on the card; ` (2)` on a name clash.
- Length: 1 to 15 minutes by default, adjustable.
- Files go to a `Nhạc Trung` folder inside the export folder chosen in Settings (else the app's
  outputs folder), with an "Mở thư mục" button. Downloaded videos are remembered and not shown again.
- Approach: 1 then 2 (below).

## Approaches considered

1. **Reuse the app's Douyin search (chosen first).** The headless browser with the user's cookie
   (`Discovery.search` / `Browser.search` in `backend/providers/douyin/discovery.py`) already searches
   Douyin by keyword for the Find page. Run it over the music keyword list with Douyin's search
   filters for publish time and sort by likes. Download with the existing fast downloader; FFmpeg
   pads portrait videos to 16:9. Little new that can break. "Hot" rests on likes and publish date.
2. **Add Douyin's hot music charts (热歌榜 / 飙升榜) (chosen second, phase 2).** Each run also takes
   the songs on the charts and searches "song name + 现场 / live" for each. Tracks what is really
   trending, but the chart is another unofficial source that can change; runs take longer.
3. **Follow channels.** Steady quality but not broad, and needs the user to find channels first.
   Not now.

The user chose 1, then 2.

## How it works today (relevant parts)

- `Browser.search(keyword, limit=30)` opens `https://www.douyin.com/search/<kw>?type=video`, scrolls,
  and collects results from the `/aweme/v1/web/search/item/` and `/aweme/v1/web/general/search/single/`
  responses, parsing each with `parse_aweme_item` (`cookie_provider.py`). It raises
  `DouyinVerificationRequired` on CAPTCHA/risk control; an interactive (visible) browser lets a
  person pass it.
- `Discovery.search` opens a **new Chromium per keyword**. Fine for the Find page's few keywords;
  slow for a dozen music keywords, so the music search should run all keywords in one browser.
- `parse_aweme_item` keeps id, desc (title), likes, duration, cover, best stream URL, width, height.
  It does **not** keep publish time (`create_time`), author nickname, or the attached music
  (`music.title`, `music.author`). The music branch needs those three.
- `_select_highest_quality_url` already picks the stream with the largest width×height, then bitrate,
  then size, and lifts share-link 720p caps.
- Downloads: the Douyin provider's `download_video(meta, dest, on_progress)` (parallel ranges) and
  `Discovery.download(douyin_id, dest)` (re-fetches a fresh URL by id). Stream URLs from search expire,
  so downloading by id is the safer path.
- `Finder` (`backend/finder.py`) is the model to follow for state (filter saved in the studio store,
  a run lock, a status message, `needs_verification`) and for the API in `backend/api/find.py`.
- `export_dir(paths, settings)` in `backend/config.py` gives the chosen export folder.
- The Find page (`frontend/src/pages/FindPage.tsx`) is the UI model: filter form, "Quét ngay",
  "Quét thủ công" (visible browser for CAPTCHA), result cards.

## Design

### Search (phase 1)

- Settings for the branch, saved like `FindFilter`: keyword list (default below), `days` (7 or 30,
  default 7), `min_likes` (default 10 000), `min_duration_sec` 60, `max_duration_sec` 900.
- Default keywords: 现场, 演唱会, live现场, 翻唱现场, 乐队现场, 音乐节, 热歌, 新歌, AI翻唱, AI歌曲, AI音乐.
  The ones containing "AI" mark their results as AI.
- One run opens one browser and searches each keyword in turn, with Douyin's filters for publish
  time and most-liked if the search page honours them (URL parameters or the filter UI; to be
  verified against the live site). Whatever Douyin returns is filtered again in the app by publish
  time, likes and duration, so the result is right even if Douyin ignores the filters.
- Results are merged by Douyin id. A video found by an AI keyword, or whose title or music mentions
  AI (AI翻唱, AI歌, AI演唱…), is labelled AI.
- Sorting: landscape (width > height) before portrait/square; within each, most likes first.
- Already-downloaded ids are hidden.
- CAPTCHA: same behaviour as Find: the run stops, the page says verification is needed and offers a
  manual run in a visible browser.
- No schedule in phase 1: runs start from the page.

### Naming

- Parse from the Douyin item: music title and author when the music is a real song (not "原声",
  "@… 创作的原声" or empty); otherwise from the title (`desc`) with hashtags, @mentions and emoji
  removed, trimmed to a sensible length.
- Kind suffix: （演唱会现场） when the title or keyword says 演唱会; （现场） for 现场 / live / 音乐节 /
  乐队现场; none otherwise. AI results start with `AI翻唱 - ` (or `AI歌曲 - ` when it is not a cover).
- Characters illegal in Windows/macOS file names are replaced; a clash gets ` (2)`, ` (3)`…
- The name is shown on the card and can be edited before downloading.

### Download and 16:9

- Download by id at the best quality available, into a temporary file, then move to
  `<export folder>/Nhạc Trung/<name>.mp4`.
- Landscape: the file is moved as is. No re-encode.
- Portrait or square: FFmpeg makes a 16:9 frame at the source height (1080 tall for a 1080×1920
  source → 1920×1080): background = the video scaled to fill and blurred, foreground = the video
  scaled to fit, centred; audio copied. Same hardware encoders as the export (NVENC / videotoolbox,
  else libx264) at a high quality setting.
- Downloads run one at a time (the existing work queue for the conversion step), with progress on
  the card. A failure on one video does not stop the others.
- Downloaded ids and file names are recorded so they are not offered again and a re-download names
  the same.

### Page "Nhạc Trung"

- Top: keyword chips (add/remove), 7/30 days, min likes, length range, "Tìm ngay" and
  "Tìm thủ công (xác minh Douyin)", the last run's message.
- Results grid: cover, Chinese name (editable), resolution (1080p / 2K / 4K), orientation
  ("Ngang" or "Dọc → 16:9"), length, likes, publish date, an "AI" badge, a checkbox.
- Actions: "Tải về N video đã chọn", "Mở thư mục".

### Phase 2: hot charts

- Each run also reads Douyin's hot music charts (热歌榜 / 飙升榜), takes the top songs, and searches
  "song + 现场" (and "song + live") alongside the keyword list. Results found this way are marked
  with the chart name.
- If reading a chart fails, the run carries on with keywords and says the chart was unavailable.
- Which endpoint or page provides the charts is to be found on the live site when phase 2 starts.

## Constraints

- Desktop app: FastAPI backend, React/Vite frontend (built `frontend/dist` is committed), pywebview
  launcher; Windows and macOS.
- Douyin access is through the user's cookie and the bundled Playwright Chromium; Douyin can demand
  verification at any time.
- UI text in Vietnamese; file names in Chinese.
- Do not change Ollama setup, permission settings, or the Shorts pipeline's behaviour.

## Calls made after the builder check (the designer's, not the user's; the user can overrule)

- **AI label is content based.** A result is labelled AI only when its title, hashtags or attached
  music mention AI (AI翻唱, AI歌, AI演唱, AI音乐, AI cover…). Being found by an AI keyword alone is
  not enough: those searches also return human singers. Only labelled files get the `AI翻唱 - ` /
  `AI歌曲 - ` prefix. The page has a filter: Tất cả / Không AI / Chỉ AI.
- **Resolution on the card comes from the search result**, which already lists every stream.
  Download by id picks the best stream again; if the file it gets is smaller than the card said,
  the card shows the real resolution afterwards (probed with ffprobe). No pre-download probe.
- **Downloaded videos stay hidden even if the file is deleted later**, but a "Hiện cả video đã tải"
  toggle shows them again (marked "Đã tải"), and they can be downloaded again.
- **Few or no results are reported, not padded.** The run message says how many were found and
  how many each filter removed (older than N days, under the likes, outside the length range,
  already downloaded), so the user knows which setting to loosen. No automatic relaxing.
- **Per run:** up to 30 results per keyword, and the run stops starting new keywords after 10
  minutes. If Douyin asks for verification part way, results collected so far are kept and shown,
  and the message says which keywords were not searched.
- **Find and Nhạc Trung never search at the same time:** they share one lock around the Douyin
  browser, and a run that finds it busy waits for the other to finish.

## Left to the builder

- Where the branch's state lives (studio store like Find, or a small table), and API shapes.
- How publish-time/sort filters are passed to Douyin's search, after checking the live page.
- Exact FFmpeg settings for the 16:9 conversion and the "AI" detection words beyond those above.
- Card layout details, within the existing design language.

## Change after phase 1 (2026-12-18)

The user asked for no AI label. The AI badge, the `AI歌曲 - ` / `AI翻唱 - ` name prefix and the
Tất cả / Không AI / Chỉ AI filter are gone. The AI keywords stay in the default list, so AI music is
still found; it is named like any other song.
