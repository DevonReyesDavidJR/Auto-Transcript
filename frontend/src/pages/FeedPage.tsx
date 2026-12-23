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
import { api, formatDuration, formatLikes } from '../api'
import type { Channel, JobState, Video } from '../api'
import { runBatch } from '../batch'
import { StageRail } from '../components/StageRail'
import { askConfirm } from '../components/confirm'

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
        api.listVideos({ channel_id: channelFilter ? Number(channelFilter) : undefined }),
      ])
      setChannels(chList)
      setVideos(vidList)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể tải danh sách video.')
    } finally {
      setLoading(false)
    }
  }, [channelFilter])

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

  const statusCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const v of videos) counts[v.status] = (counts[v.status] ?? 0) + 1
    return counts
  }, [videos])

  const sortedVideos = useMemo(() => {
    const list = statusFilter ? videos.filter((v) => v.status === statusFilter) : [...videos]
    if (sortBy === 'likes') {
      list.sort((a, b) => b.like_count - a.like_count)
    } else if (sortBy === 'newest') {
      list.sort((a, b) => b.created_at.localeCompare(a.created_at))
    } else if (sortBy === 'duration') {
      list.sort((a, b) => a.duration_sec - b.duration_sec)
    }
    return list
  }, [videos, sortBy, statusFilter])

  async function handleDelete(video: Video) {
    const name = video.th_title || video.title || `Douyin #${video.douyin_id}`
    if (
      !(await askConfirm(
        `Xóa “${name}”?\n\nPhụ đề, chú thích và file nguồn đã tải sẽ mất. Video đã xuất vẫn được giữ. Lần quét sau không thêm lại video này; muốn lấy lại, hãy dán link.`,
        'Xóa video',
      ))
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

  /** Export straight from the card: pressing it is the approval, no trip to the editor. */
  async function handleExport(video: Video) {
    setError(null)
    try {
      const { job_id } = await api.renderVideo(video.id, {})
      markStarted(video.id, job_id, 'render')
      const job = await waitJob(video.id, job_id)
      if (job.status === 'failed' && job.error) {
        setError(`Video "${video.title || video.douyin_id}": ${job.error}`)
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(err instanceof Error ? err.message : 'Không thể bắt đầu xuất video.')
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
      !(await askConfirm(
        `${STAGES[stage].label} sẽ thay toàn bộ phụ đề, kể cả phần đã sửa, của ${ids.length} video. Tiếp tục?`,
      ))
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

  const filters: { key: string; label: string; tone: string }[] = [
    { key: '', label: 'Tất cả', tone: 'text-zinc-200' },
    { key: 'new', label: 'Mới', tone: 'text-zinc-200' },
    { key: 'preparing', label: 'Đang dịch', tone: 'text-amber-300' },
    { key: 'review_ready', label: 'Chờ duyệt', tone: 'text-sky-300' },
    { key: 'rendering', label: 'Đang xuất', tone: 'text-amber-300' },
    { key: 'exported', label: 'Đã xuất', tone: 'text-emerald-300' },
    { key: 'error', label: 'Lỗi', tone: 'text-rose-300' },
  ]

  return (
    <div className="space-y-5">
      <header>
        <div>
          <h1 className="text-[26px] font-semibold leading-tight tracking-tight text-zinc-50">Kho video</h1>
          <p className="mt-1 max-w-[62ch] text-sm text-zinc-400">
            Tải, dịch, duyệt, xuất. Nút chính trên mỗi thẻ là bước kế tiếp.
          </p>
        </div>
      </header>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="group" aria-label="Lọc theo trạng thái" className="flex flex-wrap gap-1.5">
        {filters.map((f) => {
          const count = f.key ? (statusCounts[f.key] ?? 0) : videos.length
          const active = statusFilter === f.key
          if (f.key && count === 0 && !active) return null
          return (
            <button
              key={f.key || 'all'}
              type="button"
              aria-pressed={active}
              onClick={() => {
                setStatusFilter(f.key)
                setSelected(new Set())
              }}
              className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-[13px] transition-colors ${
                active
                  ? 'border-amber-400/60 bg-amber-400/10 text-zinc-50'
                  : 'border-white/[0.08] bg-panel text-zinc-300 hover:border-white/[0.18]'
              }`}
            >
              <span>{f.label}</span>
              <span className={`tabular-nums font-semibold ${f.tone}`}>{count}</span>
            </button>
          )
        })}
      </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Lọc theo kênh"
            value={channelFilter}
            onChange={(e) => {
              setChannelFilter(e.target.value)
              setSelected(new Set())
            }}
            className="rounded-lg border border-white/[0.1] bg-panel px-3 py-2 text-sm text-zinc-200"
          >
            <option value="">Tất cả kênh</option>
            {channels.map((ch) => (
              <option key={ch.id} value={String(ch.id)}>
                {ch.name}
              </option>
            ))}
          </select>
          <label className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-panel px-2.5 py-1.5">
            <ArrowUpDown className="h-3.5 w-3.5 text-zinc-500" aria-hidden="true" />
            <select
              aria-label="Sắp xếp"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortKey)}
              className="bg-transparent text-sm text-zinc-200 focus-visible:outline-none"
            >
              <option value="likes">Nhiều lượt thích nhất</option>
              <option value="newest">Mới thêm gần đây</option>
              <option value="duration">Ngắn nhất trước</option>
            </select>
          </label>
          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            title="Tải lại danh sách"
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.1] bg-panel px-3 py-2 text-sm text-zinc-200 transition-colors hover:bg-white/[0.06]"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>Làm mới</span>
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="flex items-start gap-2.5 rounded-lg border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-100">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
          <span className="whitespace-pre-line">{error}</span>
        </div>
      )}

      {(selected.size > 0 || batch) && (
        <div className="sticky top-2 z-10 flex flex-wrap items-center gap-2.5 rounded-lg border border-amber-400/30 bg-raised/95 px-4 py-3 text-sm shadow-lg shadow-black/30 backdrop-blur">
          {batch ? (
            <span className="inline-flex items-center gap-2 font-medium text-zinc-100 tabular-nums">
              <Loader2 className="h-4 w-4 animate-spin text-amber-400" aria-hidden="true" />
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
                    ? 'bg-amber-400 text-zinc-950 hover:bg-amber-300'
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

      {loading ? (
        <div className="flex items-center justify-center gap-2 py-16 text-sm text-zinc-400">
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
          <span>Đang tải kho video…</span>
        </div>
      ) : sortedVideos.length === 0 ? (
        <div className="rounded-lg border border-dashed border-white/[0.12] px-6 py-14 text-center">
          <Film className="mx-auto h-9 w-9 text-zinc-600" aria-hidden="true" />
          <p className="mt-3 text-sm font-medium text-zinc-200">
            {videos.length === 0 ? 'Kho chưa có video nào' : 'Không có video ở trạng thái này'}
          </p>
          <p className="mt-1 text-[13px] text-zinc-500">
            {videos.length === 0
              ? 'Vào Tìm video hoặc Kênh Douyin để lấy video, hoặc dán link một video lẻ ở trang Kênh Douyin.'
              : 'Chọn Tất cả để xem lại cả kho.'}
          </p>
        </div>
      ) : (
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(232px,1fr))]">
          {sortedVideos.map((video) => {
            const job = activeJobs[video.id]
            const running = job?.status === 'running' || job?.status === 'queued'
            const isBusy = video.status === 'preparing' || video.status === 'rendering' || running
            const thumb = video.preview_frame_url || video.cover_url
            const channelName = video.channel_id != null ? channelNameById.get(video.channel_id) : 'Video lẻ'
            const isSelected = selected.has(video.id)
            const needsPrepare = video.status === 'new' || video.status === 'error'
            const canExport = video.status === 'review_ready'
            const primary = video.status === 'exported' ? 'Xem & xuất lại' : 'Mở biên tập'

            return (
              <article
                key={video.id}
                className={`flex flex-col overflow-hidden rounded-lg border bg-panel transition-colors ${
                  isSelected ? 'border-amber-400/70' : 'border-white/[0.07] hover:border-white/[0.16]'
                }`}
              >
                <div className="relative aspect-[3/4] w-full overflow-hidden bg-zinc-950">
                  {thumb ? (
                    <img src={thumb} alt="" loading="lazy" className="h-full w-full object-cover" />
                  ) : (
                    <div className="flex h-full w-full items-center justify-center text-zinc-700">
                      <Film className="h-9 w-9" aria-hidden="true" />
                    </div>
                  )}
                  <label className="absolute left-1.5 top-1.5 flex h-9 w-9 items-center justify-center rounded-md bg-black/35 backdrop-blur-sm">
                    <input
                      type="checkbox"
                      checked={isSelected}
                      onChange={() => toggleSelected(video.id)}
                      disabled={!!batch}
                      aria-label={`Chọn video ${videoName(video)}`}
                      className="h-4 w-4"
                    />
                  </label>
                  {video.subtitle_lang !== 'th' && (
                    <span
                      title={video.subtitle_lang === 'en' ? 'Phụ đề tiếng Anh' : 'Phụ đề tiếng Việt'}
                      className={`absolute right-1.5 top-1.5 rounded px-1.5 py-0.5 text-[11px] font-bold text-zinc-950 ${
                        video.subtitle_lang === 'en' ? 'bg-sky-400' : 'bg-rose-300'
                      }`}
                    >
                      {video.subtitle_lang === 'en' ? 'EN' : 'VI'}
                    </span>
                  )}
                  <div className="absolute inset-x-0 bottom-0 flex items-center justify-between bg-gradient-to-t from-black/80 to-transparent px-3 pb-2 pt-8 text-xs font-medium text-white tabular-nums">
                    <span className="inline-flex items-center gap-1" title="Lượt thích trên Douyin">
                      <Heart className="h-3.5 w-3.5 text-rose-400" aria-hidden="true" />
                      {formatLikes(video.like_count)}
                    </span>
                    <span className="inline-flex items-center gap-1" title="Thời lượng">
                      <Clock className="h-3.5 w-3.5 text-zinc-300" aria-hidden="true" />
                      {formatDuration(video.duration_sec)}
                    </span>
                  </div>
                </div>

                <div className="flex flex-1 flex-col gap-3 p-3.5">
                  <StageRail video={video} />

                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[11.5px] text-zinc-500">{channelName || 'Douyin'}</p>
                    {video.th_title ? (
                      <>
                        <h3 lang="th" title={video.th_title} className="thai mt-0.5 line-clamp-2 text-[14px] leading-snug text-zinc-50">
                          {video.th_title}
                        </h3>
                        <p lang="zh" title={video.title} className="mt-0.5 truncate text-[12px] text-zinc-500">
                          {video.title}
                        </p>
                      </>
                    ) : (
                      <h3 lang="zh" title={video.title} className="mt-0.5 line-clamp-2 text-[14px] font-medium leading-snug text-zinc-100">
                        {video.title || `Douyin #${video.douyin_id}`}
                      </h3>
                    )}
                  </div>

                  {running && job && (
                    <div className="space-y-1" aria-live="polite">
                      <div className="flex items-center justify-between gap-2 text-[11.5px] text-amber-200">
                        <span className="truncate">{job.step || 'Đang xử lý…'}</span>
                        <span className="tabular-nums">{job.progress}%</span>
                      </div>
                      <div className="h-1 w-full overflow-hidden rounded-full bg-white/[0.08]">
                        <div
                          className="h-full rounded-full bg-amber-400 transition-[width] duration-300 motion-reduce:transition-none"
                          style={{ width: `${Math.max(5, job.progress)}%` }}
                        />
                      </div>
                    </div>
                  )}

                  <div className="flex items-center gap-1.5">
                    {needsPrepare ? (
                      <button
                        type="button"
                        onClick={() => handlePrepare(video)}
                        disabled={isBusy}
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-md bg-amber-400 px-3 py-2 text-[13px] font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:opacity-50"
                      >
                        {isBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" /> : <Download className="h-3.5 w-3.5" aria-hidden="true" />}
                        <span>{isBusy ? 'Đang xử lý…' : video.status === 'error' ? 'Thử lại' : 'Tải & dịch'}</span>
                      </button>
                    ) : canExport ? (
                      <button
                        type="button"
                        onClick={() => void handleExport(video)}
                        disabled={isBusy}
                        title="Xuất video với phụ đề hiện tại"
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-md bg-amber-400 px-3 py-2 text-[13px] font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:opacity-50"
                      >
                        {isBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" /> : <Film className="h-3.5 w-3.5" aria-hidden="true" />}
                        <span>{isBusy ? 'Đang xuất…' : 'Xuất video'}</span>
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => onOpenEditor(video.id)}
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-md border border-white/[0.12] px-3 py-2 text-[13px] font-semibold text-zinc-100 transition-colors hover:bg-white/[0.06]"
                      >
                        <Edit3 className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>{primary}</span>
                      </button>
                    )}
                    {(needsPrepare || canExport) && (
                      <button
                        type="button"
                        onClick={() => onOpenEditor(video.id)}
                        title="Mở biên tập"
                        aria-label={`Mở biên tập ${videoName(video)}`}
                        className="inline-flex items-center justify-center rounded-md border border-white/[0.12] px-2.5 py-2 text-zinc-300 transition-colors hover:bg-white/[0.06] hover:text-zinc-50"
                      >
                        <Edit3 className="h-4 w-4" aria-hidden="true" />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void handleDelete(video)}
                      disabled={isBusy}
                      aria-label={`Xóa video ${videoName(video)}`}
                      title="Xóa video"
                      className="inline-flex items-center justify-center rounded-md border border-white/[0.12] px-2.5 py-2 text-zinc-500 transition-colors hover:border-rose-500/50 hover:text-rose-300 disabled:opacity-45"
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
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
