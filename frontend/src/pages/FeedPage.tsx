import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowUpDown,
  Clock,
  Download,
  Edit3,
  Film,
  Heart,
  Loader2,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { STATUS_META, api, formatDuration, formatLikes } from '../api'
import type { Channel, JobState, Video } from '../api'
import { runBatch } from '../batch'

interface FeedPageProps {
  initialChannelId?: number | null
  onOpenEditor: (videoId: number) => void
}

type SortKey = 'likes' | 'newest' | 'duration'
type Stage = 'prepare' | 'translate' | 'render'

const STAGES: Record<Stage, { label: string; doing: string; start: string }> = {
  prepare: { label: 'Chuẩn bị', doing: 'Đang chuẩn bị', start: 'Đang khởi chạy tác vụ tải & dịch...' },
  translate: { label: 'Dịch lại', doing: 'Đang dịch lại', start: 'Đang khởi chạy dịch lại...' },
  render: { label: 'Xuất video', doing: 'Đang xuất', start: 'Đang khởi chạy xuất video...' },
}

const videoName = (v: Video) => v.th_title || v.title || `Douyin #${v.douyin_id}`
const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms))

export function FeedPage({ initialChannelId = null, onOpenEditor }: FeedPageProps) {
  const [channels, setChannels] = useState<Channel[]>([])
  const [videos, setVideos] = useState<Video[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [channelFilter, setChannelFilter] = useState<string>(
    initialChannelId != null ? String(initialChannelId) : '',
  )
  const [statusFilter, setStatusFilter] = useState<string>('')
  const [sortBy, setSortBy] = useState<SortKey>('likes')

  // Active jobs keyed by videoId
  const [activeJobs, setActiveJobs] = useState<Record<number, JobState>>({})
  const mountedRef = useRef(true)
  const videosRef = useRef<Video[]>([])

  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [batch, setBatch] = useState<{ stage: Stage; done: number; total: number } | null>(null)

  const loadData = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [chList, vidList] = await Promise.all([
        api.listChannels(),
        api.listVideos({
          channel_id: channelFilter ? Number(channelFilter) : undefined,
          status: statusFilter || undefined,
        }),
      ])
      setChannels(chList)
      setVideos(vidList)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể tải danh sách video.')
    } finally {
      setLoading(false)
    }
  }, [channelFilter, statusFilter])

  useEffect(() => {
    void loadData()
  }, [loadData])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    videosRef.current = videos
  }, [videos])

  const channelNameById = useMemo(() => {
    const map = new Map<number, string>()
    for (const c of channels) map.set(c.id, c.name)
    return map
  }, [channels])

  const sortedVideos = useMemo(() => {
    const list = [...videos]
    if (sortBy === 'likes') {
      list.sort((a, b) => b.like_count - a.like_count)
    } else if (sortBy === 'newest') {
      list.sort((a, b) => b.created_at.localeCompare(a.created_at))
    } else if (sortBy === 'duration') {
      list.sort((a, b) => a.duration_sec - b.duration_sec)
    }
    return list
  }, [videos, sortBy])

  async function handleDelete(video: Video) {
    const name = video.th_title || video.title || `Douyin #${video.douyin_id}`
    if (
      !window.confirm(
        `Xóa “${name}”?\n\nPhụ đề, chú thích và file nguồn đã tải sẽ mất. Video đã xuất vẫn được giữ. Lần quét sau không thêm lại video này; muốn lấy lại, hãy dán link.`,
      )
    )
      return
    setError(null)
    try {
      await api.deleteVideo(video.id)
      setVideos((prev) => prev.filter((v) => v.id !== video.id))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể xóa video.')
    }
  }

  function markStarted(videoId: number, jobId: string, stage: Stage) {
    const status = stage === 'prepare' ? 'preparing' : stage === 'render' ? 'rendering' : null
    if (status) setVideos((prev) => prev.map((v) => (v.id === videoId ? { ...v, status } : v)))
    setActiveJobs((prev) => ({
      ...prev,
      [videoId]: {
        id: jobId,
        video_id: videoId,
        stage,
        status: 'running',
        progress: 5,
        step: STAGES[stage].start,
        error: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    }))
  }

  /** Poll until the job ends, keeping the card's progress bar current; then refresh that video. */
  async function waitJob(videoId: number, jobId: string): Promise<JobState> {
    for (;;) {
      await sleep(1000)
      if (!mountedRef.current) throw new Error('Đã rời trang')
      const job = await api.getJob(jobId)
      setActiveJobs((prev) => ({ ...prev, [videoId]: job }))
      if (job.status === 'completed' || job.status === 'failed' || job.status === 'blocked') {
        const updated = await api.getVideo(videoId)
        setVideos((prev) => prev.map((v) => (v.id === videoId ? updated : v)))
        return job
      }
    }
  }

  async function handlePrepare(video: Video) {
    setError(null)
    try {
      const { job_id } = await api.prepareVideo(video.id)
      markStarted(video.id, job_id, 'prepare')
      const job = await waitJob(video.id, job_id)
      if (job.status === 'failed' && job.error) {
        setError(`Video "${video.title || video.douyin_id}": ${job.error}`)
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(err instanceof Error ? err.message : 'Không thể bắt đầu tải & dịch video.')
      }
    }
  }

  function toggleSelected(videoId: number) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (!next.delete(videoId)) next.add(videoId)
      return next
    })
  }

  async function handleBatch(stage: Stage) {
    const ids = sortedVideos.filter((v) => selected.has(v.id)).map((v) => v.id)
    if (ids.length === 0) return
    if (
      stage !== 'render' &&
      !window.confirm(
        `${STAGES[stage].label} sẽ thay toàn bộ phụ đề, kể cả phần đã sửa, của ${ids.length} video. Tiếp tục?`,
      )
    )
      return
    setError(null)
    let provider = ''
    if (stage === 'translate') {
      try {
        provider = (await api.getSettings()).translation_provider || 'local'
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Không đọc được cài đặt.')
        return
      }
    }
    let current = ids[0]
    setBatch({ stage, done: 0, total: ids.length })
    const { failed } = await runBatch(ids, {
      isBusy: (id) => {
        const v = videosRef.current.find((x) => x.id === id)
        return !v || v.status === 'preparing' || v.status === 'rendering'
      },
      start: async (id) => {
        current = id
        const v = videosRef.current.find((x) => x.id === id)
        if (stage === 'render' && (!v?.raw_path || v.status === 'new')) {
          // Not prepared yet: no source to export, so download, transcribe and translate first.
          const prep = await api.prepareVideo(id)
          markStarted(id, prep.job_id, 'prepare')
          const done = await waitJob(id, prep.job_id)
          if (done.status !== 'completed') throw new Error(done.error || 'Chuẩn bị thất bại')
        }
        const { job_id } =
          stage === 'prepare'
            ? await api.prepareVideo(id)
            : stage === 'translate'
              ? await api.retranslateVideo(id, provider)
              : await api.renderVideo(id, {})
        markStarted(id, job_id, stage)
        return job_id
      },
      wait: (jobId) => waitJob(current, jobId),
      onProgress: (done, total) => setBatch({ stage, done, total }),
      cancelled: () => !mountedRef.current,
    })
    if (!mountedRef.current) return
    setBatch(null)
    setSelected(new Set())
    const lines = Object.entries(failed).map(([id, msg]) => {
      const v = videosRef.current.find((x) => x.id === Number(id))
      return `• ${v ? videoName(v) : `#${id}`}: ${msg}`
    })
    if (lines.length) setError(`${lines.length}/${ids.length} video lỗi:\n${lines.join('\n')}`)
  }

  const allSelected = sortedVideos.length > 0 && sortedVideos.every((v) => selected.has(v.id))

  return (
    <div className="space-y-6">
      {/* Header & Filters */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Kho Video</h1>
          <p className="mt-1 text-sm text-slate-400">
            Chọn video để tải không watermark, tách nhạc nền và dịch phụ đề tiếng Thái.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <select
            aria-label="Lọc theo kênh"
            value={channelFilter}
            onChange={(e) => {
              setChannelFilter(e.target.value)
              setSelected(new Set())
            }}
            className="rounded-lg border border-white/[0.1] bg-[#121216] px-3 py-2 text-sm text-zinc-200 focus-visible:border-amber-400 focus-visible:outline-none"
          >
            <option value="">Tất cả kênh</option>
            {channels.map((ch) => (
              <option key={ch.id} value={String(ch.id)}>
                {ch.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Lọc theo trạng thái"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value)
              setSelected(new Set())
            }}
            className="rounded-lg border border-white/[0.1] bg-[#121216] px-3 py-2 text-sm text-zinc-200 focus-visible:border-amber-400 focus-visible:outline-none"
          >
            <option value="">Tất cả trạng thái</option>
            <option value="new">Mới</option>
            <option value="preparing">Đang chuẩn bị</option>
            <option value="review_ready">Sẵn sàng duyệt</option>
            <option value="rendering">Đang xuất</option>
            <option value="exported">Đã xuất</option>
            <option value="error">Lỗi</option>
          </select>

          <div className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#121216] px-2.5 py-1.5">
            <ArrowUpDown className="h-3.5 w-3.5 text-slate-400" />
            <select
              aria-label="Sắp xếp"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortKey)}
              className="rounded-md bg-transparent text-sm text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
            >
              <option value="likes">Lượt thích cao nhất</option>
              <option value="newest">Mới thêm gần đây</option>
              <option value="duration">Ngắn nhất trước</option>
            </select>
          </div>

          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-[#121216] px-3 py-2 text-sm text-zinc-200 transition-colors hover:bg-white/[0.06] hover:text-white"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            <span>Làm mới</span>
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span className="whitespace-pre-line">{error}</span>
        </div>
      )}

      {(selected.size > 0 || batch) && (
        <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2.5 rounded-xl border border-white/[0.1] bg-[#16161b]/95 px-4 py-3 text-sm backdrop-blur">
          {batch ? (
            <span className="inline-flex items-center gap-2 font-medium text-zinc-100 tabular-nums">
              <Loader2 className="h-4 w-4 animate-spin" />
              {STAGES[batch.stage].doing} {Math.min(batch.done + 1, batch.total)}/{batch.total}
            </span>
          ) : (
            <span className="font-medium text-zinc-100 tabular-nums">Đã chọn {selected.size} video</span>
          )}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setSelected(allSelected ? new Set() : new Set(sortedVideos.map((v) => v.id)))}
              disabled={!!batch}
              className="rounded-lg border border-white/[0.1] px-3 py-1.5 text-zinc-200 transition-colors hover:bg-white/[0.06] disabled:opacity-45"
            >
              {allSelected ? 'Bỏ chọn tất cả' : 'Chọn tất cả'}
            </button>
            {(Object.keys(STAGES) as Stage[]).map((stage) => (
              <button
                key={stage}
                type="button"
                onClick={() => void handleBatch(stage)}
                disabled={!!batch}
                className={`rounded-lg px-3 py-1.5 font-semibold transition-colors disabled:opacity-45 ${
                  stage === 'render'
                    ? 'bg-zinc-50 text-zinc-950 hover:bg-white'
                    : 'border border-white/[0.1] text-zinc-100 hover:bg-white/[0.06]'
                }`}
              >
                {STAGES[stage].label}
              </button>
            ))}
            <button
              type="button"
              onClick={() => setSelected(new Set())}
              disabled={!!batch}
              className="rounded-lg px-3 py-1.5 text-zinc-400 transition-colors hover:text-zinc-100 disabled:opacity-45"
            >
              Bỏ chọn
            </button>
          </div>
        </div>
      )}

      {/* Video Grid */}
      {loading ? (
        <div className="flex items-center justify-center gap-2 py-16 text-sm text-slate-400">
          <Loader2 className="h-5 w-5 animate-spin" />
          <span>Đang tải kho video...</span>
        </div>
      ) : sortedVideos.length === 0 ? (
        <div className="rounded-xl border border-white/[0.08] bg-[#121216] px-6 py-16 text-center">
          <Film className="mx-auto h-10 w-10 text-slate-600" />
          <p className="mt-3 text-sm font-medium text-slate-300">Chưa có video nào phù hợp bộ lọc</p>
          <p className="mt-1 text-xs text-slate-500">
            Hãy vào mục Kênh Douyin để quét kênh hoặc dán link video lẻ.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {sortedVideos.map((video) => {
            const meta = STATUS_META[video.status] ?? {
              label: video.status,
              badgeClass: 'bg-slate-800 text-slate-200 border-slate-700',
            }
            const job = activeJobs[video.id]
            const isBusy =
              video.status === 'preparing' ||
              video.status === 'rendering' ||
              job?.status === 'running' ||
              job?.status === 'queued'
            const thumb = video.preview_frame_url || video.cover_url
            const channelName =
              video.channel_id != null ? channelNameById.get(video.channel_id) : 'Video lẻ'

            return (
              <article
                key={video.id}
                className="flex flex-col overflow-hidden rounded-xl border border-white/[0.08] bg-[#121216] transition-colors hover:border-white/[0.16]"
              >
                {/* Thumbnail */}
                <div className="relative aspect-[4/5] w-full overflow-hidden bg-slate-950">
                  {thumb ? (
                    <img
                      src={thumb}
                      alt={video.title || video.douyin_id}
                      loading="lazy"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <div className="flex h-full w-full items-center justify-center text-slate-600">
                      <Film className="h-10 w-10" />
                    </div>
                  )}

                  <label className="absolute right-2 top-2 flex h-9 w-9 cursor-pointer items-center justify-center">
                    <input
                      type="checkbox"
                      checked={selected.has(video.id)}
                      onChange={() => toggleSelected(video.id)}
                      disabled={!!batch}
                      aria-label={`Chọn video ${videoName(video)}`}
                      className="h-5 w-5 cursor-pointer accent-amber-400"
                    />
                  </label>

                  {/* Top status badge */}
                  <div className="absolute left-3 top-3">
                    <span
                      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold backdrop-blur-md ${meta.badgeClass}`}
                    >
                      {meta.label}
                    </span>
                  </div>

                  {/* Bottom metrics overlay */}
                  <div className="absolute inset-x-0 bottom-0 flex items-center justify-between bg-gradient-to-t from-black/85 via-black/40 to-transparent px-3 pb-2.5 pt-8 text-xs font-medium text-white tabular-nums">
                    <span className="inline-flex items-center gap-1">
                      <Heart className="h-3.5 w-3.5 text-rose-400" />
                      {formatLikes(video.like_count)}
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <Clock className="h-3.5 w-3.5 text-slate-300" />
                      {formatDuration(video.duration_sec)}
                    </span>
                  </div>
                </div>

                {/* Body */}
                <div className="flex flex-1 flex-col justify-between gap-3 p-4">
                  <div>
                    <p className="text-[11px] font-medium text-indigo-400">
                      {channelName || 'Douyin'}
                    </p>
                    <h3
                      title={video.title || video.douyin_id}
                      className="mt-1 line-clamp-2 text-sm font-medium leading-snug text-slate-100"
                    >
                      {video.th_title || video.title || `Douyin #${video.douyin_id}`}
                    </h3>
                  </div>

                  {/* Inline progress bar when preparing */}
                  {job && (job.status === 'running' || job.status === 'queued') && (
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[11px] text-indigo-300">
                        <span className="truncate">{job.step || 'Đang xử lý...'}</span>
                        <span className="tabular-nums">{job.progress}%</span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                        <div
                          className="h-full rounded-full bg-indigo-500 transition-[width] duration-300 motion-reduce:transition-none"
                          style={{ width: `${Math.max(5, job.progress)}%` }}
                        />
                      </div>
                    </div>
                  )}

                  {/* Actions */}
                  <div className="flex items-center gap-2">
                    {(video.status === 'new' || video.status === 'error') && (
                      <button
                        type="button"
                        onClick={() => handlePrepare(video)}
                        disabled={isBusy}
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-zinc-50 px-3 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-white disabled:opacity-45"
                      >
                        {isBusy ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Download className="h-3.5 w-3.5" />
                        )}
                        <span>{isBusy ? 'Đang xử lý...' : 'Tải & Dịch'}</span>
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => onOpenEditor(video.id)}
                      className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-semibold transition ${
                        video.status === 'new' || video.status === 'error'
                          ? 'border border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700'
                          : 'flex-1 bg-zinc-50 text-zinc-950 hover:bg-white'
                      }`}
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                      <span>Mở biên tập</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => void handleDelete(video)}
                      disabled={isBusy}
                      aria-label={`Xóa video ${video.th_title || video.title || video.douyin_id}`}
                      title="Xóa video"
                      className="inline-flex items-center justify-center rounded-lg border border-white/[0.1] px-2.5 py-2 text-zinc-400 transition-colors hover:border-rose-500/40 hover:text-rose-300 disabled:opacity-45"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </div>
  )
}
