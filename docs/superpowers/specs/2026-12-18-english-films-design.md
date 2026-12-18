# Phim: AI short films with English subtitles

## Intent

The user publishes Douyin videos with Thai subtitles. They now also want to publish **AI short films**
(AI短剧, AI漫剧, AI短片) with **English subtitles**, as a separate line of work beside the Thai one:
"Thêm mục phim, phần này cần sub tiếng anh, phim ngắn AI". Our reading, not contradicted: the films go
to an English-speaking channel, kept apart from the Thai channel.

Success: from one sidebar entry, "Phim", the user can (a) take a multi-episode AI drama and have its
episodes exported in order with English subtitles, and (b) find single AI films by keyword, pick some,
and take them through the usual review and export, in English. Everything Thai keeps working exactly
as today, and Thai and English videos can be in progress at the same time.

## Goals

- A new sidebar entry **Phim** (after Nhạc Trung) with two parts:
  - **Phim bộ** (series): paste a link to one episode, the app takes the whole collection (合集), the
    user approves it, and the app exports its episodes in order, like the Series page does today.
  - **Phim lẻ** (single films): automatic search over several film keywords, preferring recent, liked
    videos, like the Nhạc Trung page; the user ticks videos and sends them to **Kho video**.
- **English subtitles** for every video that comes from Phim: speech subtitles, the Chinese text in the
  picture replaced by English, the title and the exported file name in English.
- A video's subtitle language is a property of the video (Thai or English). The one pipeline reads it.

## Non-goals

- **Dubbing (lồng tiếng)** is not in this work. The user agreed to subtitles first and dubbing later,
  as a separate step with an on/off switch in Phim. Nothing here should make it harder: keep the
  original audio untouched.
- No other languages than Thai and English. No per-user choice of language for non-film videos.
- Hot charts or ranking pages for films.
- Uploading to any platform.

## Anti-goals

- A Thai video that comes out in English, or the reverse. A wrong-language export is worse than no
  export.
- Any slowdown or behaviour change on the Thai path: the recent speed work (one video at a time in the
  heavy steps, Pillow text drawing, OCR skipping unchanged frames) must apply to English too, unchanged.
- A Chinese line left in an English subtitle, as is already guarded for Thai.

## Constraints

- Desktop app (FastAPI backend, React/Vite frontend with `frontend/dist` committed, pywebview), on
  Windows and macOS. Translation is offline through Ollama (the user's choice of model), with the free
  Google translator as the existing fallback. Ollama itself is not to be changed.
- Speech recognition stays Chinese (the sources are Chinese).
- The Douyin browser is shared through `BROWSER_LOCK` (Find, Nhạc Trung, and now Phim lẻ).
- Existing databases must keep working: a new column defaults to Thai.

## Approaches

1. **Each video carries its language** (chosen). A `subtitle_lang` of `th` or `en` on the video (and
   on a series), read by translation, its checks, cleaning, line wrapping, fonts, the vision judge's
   prompt, the title and the file name. Phim bộ reuses the Series core with a language on each
   collection; Phim lẻ reuses the Nhạc Trung search shape and adds videos to Kho video with `en`.
   One pipeline, so speed fixes and bug fixes serve both. Cost: every place that silently assumes Thai
   has to be found and split; larger than Nhạc Trung.
2. **One app-wide switch in Settings.** Least work, but Thai and English cannot run side by side, and a
   wrong switch exports a whole batch in the wrong language. Rejected: works against keeping two
   channels apart.
3. **A copied English pipeline.** Fast start, but every fix is made twice and the two drift. Rejected.

The user picked approach 1.

## Decided

- **Both kinds** of film: Phim bộ and Phim lẻ (user: "C").
- **Subtitles only for now**; dubbing later behind a switch (user: "ok").
- **Approach 1** (user: "cách 1").
- Proposals the user did not object to:
  - Phim bộ is kept apart from Series: the Series page lists only Thai collections, Phim only English.
  - Phim lẻ videos go into Kho video marked **EN** and go through the normal translate, preview, edit
    and export steps; they are not exported automatically.
  - English subtitles keep today's subtitle look and position.
  - Chinese subtitles burned into the picture are blurred as today; other Chinese text in the picture is
    replaced by English.
  - Translation is asked as natural spoken English for film dialogue.
  - Export folder: `Phim` inside the current export folder; `Phim/<series title>/Ep 01 …` for Phim bộ,
    `Phim/<film title>.mp4` for Phim lẻ.

## The English path, as the user meets it

- Phim bộ: same controls as Series today (paste link, approve, the daily export runs), list shows only
  English collections, each episode exported as `Phim/<English series title>/Ep NN - <English title>.mp4`.
- Phim lẻ: keyword chips with film defaults (AI短剧, AI短片, AI电影, AI漫剧, AI动画短片), 7/30 days,
  minimum likes, length range, "Tìm ngay", cards with cover, resolution, likes, posted date, and a
  bottom bar "Đưa vào Kho video (N)". Already-added videos are hidden unless ticked otherwise.
- Kho video and the editor show an **EN** badge on English videos; every label that says "Thái" for the
  subtitle text says "Anh" for them.

## Calls made after the builder check

These are our calls (the user can overrule them when reading):

- **One worker, two lines.** Phim bộ gets its **own on/off switch, its own episodes-per-day count**
  (default the same as Series) and its own status message on the Phim page. A single worker serves both
  lines in turn, so the heavy steps still take one video at a time. Series' state, locks and checkpoints
  are keyed so the two lines never read each other's (a language prefix or a language column, the
  builder's choice). Output files are named by language (`_thai` / `_en`), never reusing a Thai render.
- **A video or collection belongs to one line.** If a pasted link or a search result is already in
  the app in Thai (Kho video or Series), Phim does not take it and says so ("Đã có trong Kho video,
  tiếng Thái"); the same the other way round. No video is ever switched between languages. The unique
  keys stay as they are.
- **Pasting a link in Phim bộ** works exactly as Series does today (the app finds the collection the
  episode belongs to, and any others it discovers from it), registering them as English collections that
  each wait for approval. A link that belongs to no collection is refused with a message pointing to Phim
  lẻ.
- **English series title**: translated once when the collection is registered, shown and editable on
  the Phim page, stored; the export folder uses the stored title, so it stays stable. If translation
  fails the Chinese title is kept and can be edited. Episode files: `Ep NN - <English episode title>`,
  falling back to `Ep NN`.
- **Vision judge**: its prompt takes the language and the kind of video; for English it describes a short
  film for English viewers. No new test set beyond the existing judge tests run with the English prompt.
  In-picture English uses the same font as the English subtitle.
- **Phim lẻ storage**: its own table beside `music_videos`; "already added" means present in Kho video
  (any language). Cards show the Chinese title as it is; the English title is made when the video is
  translated in Kho video.
- **Only Phim sets English.** Find, Kênh Douyin and Series keep adding Thai videos; there is no language
  picker elsewhere. The Series page lists only Thai collections and otherwise does not change.

## Left to the builder

- The exact name and storage of the language field (a column on `videos` and on `mixes`), and how the
  internal `th_text`/`th_title` fields are reused for English text (renaming them is not required).
- English line wrapping (on spaces, balanced, same shrink rule as Thai) and the English font (the
  bundled Kanit has Latin glyphs; any bundled bold sans that reads well is fine).
- The English checks for a translation: no Han characters, mostly Latin letters; a bad line goes to
  the existing retry and fallback chain with the target set to English.
- Defaults for Phim lẻ's filter (likes, length) and Phim bộ's episodes per day, following Series and
  Nhạc Trung.
- Whether Phim lẻ shares code with Nhạc Trung's search service or has its own small service.
