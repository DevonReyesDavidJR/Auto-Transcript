import type { JobState } from './api'

export interface BatchOptions {
  isBusy(id: number): boolean
  start(id: number): Promise<string>
  wait(jobId: string): Promise<JobState>
  /** done of total finished; id is the video being worked on now (or the last one). */
  onProgress(done: number, total: number, id: number): void
  cancelled(): boolean
}

/** One video at a time: the GPU runs one job well, several badly. A failure never stops the rest. */
export async function runBatch(ids: number[], o: BatchOptions) {
  const failed: Record<number, string> = {}
  const skipped: number[] = []
  for (const [i, id] of ids.entries()) {
    if (o.cancelled()) break
    o.onProgress(i, ids.length, id)
    if (o.isBusy(id)) {
      skipped.push(id)
      continue
    }
    try {
      const job = await o.wait(await o.start(id))
      if (job.status !== 'completed') failed[id] = job.error || job.status
    } catch (err) {
      failed[id] = err instanceof Error ? err.message : String(err)
    }
  }
  if (ids.length && !o.cancelled()) o.onProgress(ids.length, ids.length, ids[ids.length - 1])
  return { failed, skipped }
}
