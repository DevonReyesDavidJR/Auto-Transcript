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

interface FeedPageProps {
  initialChannelId?: number | null
  onOpenEditor: (videoId: number) => void
}

type SortKey = 'likes' | 'newest' | 'duration'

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

  // Active prepare jobs keyed by videoId
  const [activeJobs, setActiveJobs] = useState<Record<number, JobState>>({})
  const pollTimersRef = useRef<Record<number, number>>({})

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
    const timers = pollTimersRef.current
    return () => {
      for (const timerId of Object.values(timers)) {
        window.clearInterval(timerId)
      }
    }
  }, [])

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

  async function handlePrepare(video: Video) {
    setError(null)
    try {
      const { job_id } = await api.prepareVideo(video.id)
      setVideos((prev) =>
        prev.map((v) => (v.id === video.id ? { ...v, status: 'preparing' } : v)),
      )
      setActiveJobs((prev) => ({
        ...prev,
        [video.id]: {
          id: job_id,
          video_id: video.id,
          stage: 'prepare',
          status: 'running',
          progress: 5,
          step: 'Đang khởi chạy tác vụ tải & dịch...',
          error: null,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
      }))

      if (pollTimersRef.current[video.id]) {
        window.clearInterval(pollTimersRef.current[video.id])
      }

      pollTimersRef.current[video.id] = window.setInterval(async () => {
        try {
          const job = await api.getJob(job_id)
          setActiveJobs((prev) => ({ ...prev, [video.id]: job }))
          if (job.status === 'completed' || job.status === 'failed' || job.status === 'blocked') {
            window.clearInterval(pollTimersRef.current[video.id])
            delete pollTimersRef.current[video.id]
            const updated = await api.getVideo(video.id)
            setVideos((prev) => prev.map((v) => (v.id === video.id ? updated : v)))
            if (job.status === 'failed' && job.error) {
              setError(`Video "${video.title || video.douyin_id}": ${job.error}`)
            }
          }
        } catch {
          window.clearInterval(pollTimersRef.current[video.id])
          delete pollTimersRef.current[video.id]
        }
      }, 1000)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể bắt đầu tải & dịch video.')
    }
  }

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
            onChange={(e) => setChannelFilter(e.target.value)}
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
            onChange={(e) => setStatusFilter(e.target.value)}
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
          <span>{error}</span>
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
