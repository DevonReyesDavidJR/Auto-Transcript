# Batch actions in the video library — short design

**Why:** each video is prepared, re-translated and exported one at a time from the editor. With many videos that is slow, repetitive clicking.

**Goal:** in Kho Video (FeedPage), pick several videos and run Chuẩn bị, Dịch lại or Xuất video on all of them in one click.

**Non-goals:** batch find-and-replace in subtitles, and batch subtitle edits. Subtitles are still edited in the editor.

**Anti-goals:** running jobs in parallel on the one GPU; one failure stopping the rest.

## Behaviour
- Each card has a checkbox, and "Chọn tất cả" selects every video under the current filter.
- While anything is selected, a bar shows: "Đã chọn N video · [Chuẩn bị] [Dịch lại] [Xuất video] [Bỏ chọn]".
- Videos run one after another: start the job, poll it until it finishes, then go to the next. Videos already preparing or rendering are skipped. A failure is shown on that video and the batch goes on.
- The bar shows progress ("Đang xuất 4/12"). Each card shows its own progress bar, the same one single prepare already uses.
- Chuẩn bị and Dịch lại overwrite edited subtitles, so they ask to confirm first, as the editor does.
- Settings: each job uses the saved settings (Whisper model, translator, resolution). Dịch lại sends the saved `translation_provider`.

## Approaches
1. **Frontend loop over the existing per-video endpoints (chosen).** No backend change; it reuses `prepareVideo`, `retranslateVideo`, `renderVideo` and `getJob`. Limit: the batch stops if the tab is closed.
2. Backend batch endpoint with a server-side queue. It survives closing the tab, but needs a new queue, new state and new tests for little gain in a desktop app that stays open.
3. Firing every job at once. Rejected: jobs would compete for the GPU and MLX.
