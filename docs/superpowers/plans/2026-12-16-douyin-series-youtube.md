# Douyin series to YouTube Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal** — Discover Chinese food series and dub and publish approved episodes in order.
**Architecture** — Keep FastAPI, SQLite and React. Use DTK v5 on loopback or the browser with DTK parsing. A durable single worker owns scheduled uploads.
**Tech Stack** — macOS, Python 3.12, Playwright, FFmpeg, Whisper, local translation, Kanya, YouTube Data API.
**Spec** — docs/superpowers/specs/2026-12-16-douyin-series-youtube-design.md

## Global Constraints

One approved series per Mac calendar day. Maximum 10 new uploads, long episodes retain source aspect. One playlist per series per destination. Local processing. Preserve manual editing. Never publish during development.

## Review Focus

- Repeated cursors must terminate and flag incomplete results.
- A new series by an approved author needs its own decision.
- A translation that runs long gets two shorter attempts before blocking publication.
- An interrupted upload must reconcile before another insert.
- A restart at midnight must preserve episode order and the day cap.

### Task 1 — Discovery
- [ ] Add tests/test_series.py with test_pagination checking distinct numbered episodes, repeated cursor errors and DTK 202 polling. Run uv run pytest tests/test_series.py for expected import failure.
- [ ] Implement backend/providers/douyin/dtk.py and discovery.py. Expose discover(seed_id: str) and episodes(mix_id: str) using related posts, author mixes, mix posts, raw episode numbers and clean media. Support browser fallback, verification and task resumption.
- [ ] Run uv run pytest tests/test_series.py and check the 64-episode sample. Commit discovery files.

### Task 2 — Scheduling
- [ ] Add failing tests in tests/test_schedule.py for two series sharing an author, a gap, revoke, two workers and midnight. Assert day 7 ends at 64 and day 8 starts the next series.
- [ ] Add backend/series.py with SQLite migrations and next_episode(channel_id: str, day: str), per-destination approvals, episode uniqueness, a single worker lock and persisted publication checkpoints. Start from backend/api/app.py lifespan.
- [ ] Run uv run pytest tests/test_schedule.py and commit scheduling files.

### Task 3 — Thai audio and video
- [ ] Add tests/test_local_media.py checking Thai output, two retries, overflow stop, and 180 versus 181 seconds. Run before implementing.
- [ ] Add backend/providers/ai/local.py with translate_segments and synthesize matching existing providers. Wire backend/providers/ai/__init__.py and backend/pipeline/orchestrator.py, video.py. Preserve manual mode. Use local models and Kanya, clean streams, disk checks, portrait canvas for Shorts and native long video.
- [ ] Run uv run pytest tests/test_local_media.py and time an actual sample. Commit media files.

### Task 4 — YouTube
- [ ] Add tests/test_youtube.py simulating token refresh, interrupted upload, uncertain playlist creation and retry after insertion. Assert one remote video and one membership.
- [ ] Implement backend/youtube.py with desktop OAuth, Keychain, resumable upload and playlist reconciliation. Use publish(channel_id, episode) with durable checkpoints from task 2. Check consent and approval before side effects.
- [ ] Run uv run pytest tests/test_youtube.py and commit publisher files.

### Task 5 — Operator experience
- [ ] Test status, approve, revoke and automation switch in tests/test_api.py before adding routes in backend/api/series.py.
- [ ] Wire frontend/src/App.tsx, api.ts, pages/SeriesPage.tsx and pages/SettingsPage.tsx for discovery, review, OAuth, progress, next episode, pause and recovery.
- [ ] Run uv run pytest -q, npm --prefix frontend run build and npm --prefix frontend run lint. Verify UI with Playwright and a local sample. Check existing data and report live credentials or quota limitations. Commit scoped files.
