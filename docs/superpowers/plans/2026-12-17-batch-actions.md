# Batch Actions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In Kho Video, select several videos and run Chuẩn bị, Dịch lại or Xuất video on them one after another.

**Architecture:** Frontend only. `runBatch` in `frontend/src/batch.ts` is a pure sequential loop. It starts a job, waits for it to finish, records any failure and moves on. It is tested with Node's built-in test runner. FeedPage adds the checkboxes and the action bar, and wires `runBatch` to the existing `api.prepareVideo`, `api.retranslateVideo`, `api.renderVideo` and `api.getJob` calls.

**Tech Stack:** React + TypeScript (Vite), Tailwind, lucide-react; `node --test` (Node 24, native type stripping) for the pure helper.

**Spec:** `docs/superpowers/specs/2026-12-17-batch-actions-design.md`

## Global Constraints
- No backend change and no new dependency.
- Jobs run one at a time, never in parallel.
- One failure never stops the batch.
- UI text is in Vietnamese: "Đã chọn N video", "Chọn tất cả", "Chuẩn bị", "Dịch lại", "Xuất video", "Bỏ chọn", "Đang <action> i/N".

## Review Focus
- A video that is already `preparing`/`rendering` is skipped and not counted as a failure (Task 1 test `skips busy`).
- A start call that throws, such as a 409 or a 400 "chưa có lời thoại", counts as a failure for that video, and the batch continues (Task 1 test `continues after start error`).
- A job that ends `blocked` counts as a failure (Task 1 test `blocked is failure`).
- Changing the filter while a batch runs: the selection is cleared on filter change, but the running batch keeps its own id list (Task 2, manual check).
- The page unmounts mid-batch: the loop must stop starting new jobs (Task 2, `cancelled` ref checked before each start).

---

### Task 1: Sequential batch runner

**Files:**
- Create: `frontend/src/batch.ts`
- Test: `frontend/src/batch.test.ts`

**Interfaces:**
- Produces: `runBatch(ids: number[], opts: { isBusy(id: number): boolean; start(id: number): Promise<string>; wait(jobId: string): Promise<JobState>; onProgress(done: number, total: number, id: number): void; cancelled(): boolean }): Promise<{ failed: Record<number, string>; skipped: number[] }>`. A job ending `failed` or `blocked` adds `failed[id] = job.error ?? job.status`. A thrown start/wait adds `failed[id] = err.message`.

- [ ] **Step 1: Write the failing tests** with `node:test` and `node:assert/strict`: `runs in order` (start is called with ids in order, and no start happens before the previous wait resolves); `skips busy`; `continues after start error`; `blocked is failure`; `stops when cancelled`.
- [ ] **Step 2: Run** `node --test src/batch.test.ts` from `frontend/`. Expected: FAIL, module not found.
- [ ] **Step 3: Implement `runBatch`** as a plain `for` loop with `await`.
- [ ] **Step 4: Run** `node --test src/batch.test.ts`. Expected: 5 pass.
- [ ] **Step 5: Commit** `feat: sequential batch runner`.

### Task 2: Selection and action bar in FeedPage

**Files:**
- Modify: `frontend/src/pages/FeedPage.tsx`

**Interfaces:**
- Consumes: `runBatch` from Task 1; `api.prepareVideo(id)`, `api.retranslateVideo(id, settings.translation_provider)`, `api.renderVideo(id, {})`, `api.getJob`, `api.getSettings`.

- [ ] **Step 1:** State `selected: Set<number>` (cleared when the filters change) and `batch: { label: string; done: number; total: number } | null`. Add a checkbox in the card's top-right corner with `aria-label="Chọn video …"`.
- [ ] **Step 2:** Add an action bar, shown when `selected.size > 0` or a batch is running: "Đã chọn N video", "Chọn tất cả" (selects every `sortedVideos` id), three action buttons and "Bỏ chọn". The buttons are disabled while a batch runs, and the bar then shows `Đang <action> done/total`.
- [ ] **Step 3:** Chuẩn bị and Dịch lại first `window.confirm("… sẽ thay toàn bộ phụ đề, kể cả phần đã sửa, của N video. Tiếp tục?")`.
- [ ] **Step 4:** Handle progress. `wait` polls `api.getJob` every 1000 ms and calls `setActiveJobs` on each poll, so cards show their existing progress bar. It resolves on a terminal status and then refreshes that video with `api.getVideo`. Refactor the existing single `handlePrepare` polling to share this `waitJob` helper, without duplicating it.
- [ ] **Step 5:** When the batch ends, list failures in `error` as `"<tên video>: <lỗi>"`, one per line, and clear the selection.
- [ ] **Step 6: Verify** with `npm run build && npm run lint` in `frontend/`, both clean. Then check by hand in the app: select 2 videos, run Xuất video, and see them run one at a time with the counter going 1/2 then 2/2.
- [ ] **Step 7: Commit** `feat: batch prepare, retranslate and export in the video library`.
