// Run: node --test src/batch.test.ts
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { runBatch } from './batch.ts'
import type { JobState } from './api'

const job = (status: string, error: string | null = null) => ({ status, error }) as JobState

function opts(over: Partial<Parameters<typeof runBatch>[1]> = {}) {
  const log: string[] = []
  return {
    log,
    o: {
      isBusy: () => false,
      start: async (id: number) => { log.push(`start ${id}`); return `j${id}` },
      wait: async (jobId: string) => { await new Promise((r) => setTimeout(r, 5)); log.push(`done ${jobId}`); return job('completed') },
      onProgress: () => {},
      cancelled: () => false,
      ...over,
    },
  }
}

test('runs in order', async () => {
  const { log, o } = opts()
  const res = await runBatch([1, 2, 3], o)
  assert.deepEqual(log, ['start 1', 'done j1', 'start 2', 'done j2', 'start 3', 'done j3'])
  assert.deepEqual(res, { failed: {}, skipped: [] })
})

test('skips busy', async () => {
  const { log, o } = opts({ isBusy: (id) => id === 2 })
  const res = await runBatch([1, 2], o)
  assert.deepEqual(res.skipped, [2])
  assert.deepEqual(res.failed, {})
  assert.ok(!log.includes('start 2'))
})

test('continues after start error', async () => {
  const { log, o } = opts()
  const start = o.start
  o.start = async (id) => { if (id === 1) throw new Error('chưa có lời thoại'); return start(id) }
  const res = await runBatch([1, 2], o)
  assert.deepEqual(res.failed, { 1: 'chưa có lời thoại' })
  assert.ok(log.includes('done j2'))
})

test('blocked is failure', async () => {
  const { o } = opts({ wait: async () => job('blocked') })
  assert.deepEqual((await runBatch([7], o)).failed, { 7: 'blocked' })
  const { o: o2 } = opts({ wait: async () => job('failed', 'hết dung lượng') })
  assert.deepEqual((await runBatch([7], o2)).failed, { 7: 'hết dung lượng' })
})

test('stops when cancelled', async () => {
  let stop = false
  const { log, o } = opts({ cancelled: () => stop })
  const wait = o.wait
  o.wait = async (j) => { stop = true; return wait(j) }
  await runBatch([1, 2], o)
  assert.ok(!log.includes('start 2'))
})

test('reports progress', async () => {
  const seen: string[] = []
  const { o } = opts({ onProgress: (d, t, id) => seen.push(`${d}/${t}#${id}`) })
  await runBatch([4, 5], o)
  assert.deepEqual(seen, ['0/2#4', '1/2#5', '2/2#5'])
})
