import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { AlertTriangle, Edit3, Film, Loader2, Play, Search, ShieldAlert, X } from 'lucide-react'
import { STATUS_META, api, formatDuration, formatLikes } from '../api'
import type { FindFilter, FindStatus, Video } from '../api'

const FIELD =
  'w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none'
const LABEL = 'mb-1.5 block text-xs font-medium text-zinc-300'

function orientationLabel(v: Video): string {
  if (!v.width || !v.height) return 'Chưa rõ khung'
  if (v.width === v.height) return 'Vuông'
  return v.height > v.width ? 'Dọc' : 'Ngang'
}

export function FindPage({ onOpenEditor }: { onOpenEditor: (videoId: number) => void }) {
  const [status, setStatus] = useState<FindStatus | null>(null)
  const [filter, setFilter] = useState<FindFilter | null>(null)
  const [translatedTopic, setTranslatedTopic] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<Video | null>(null)
  const [openingId, setOpeningId] = useState<number | null>(null)
  // Set when a run starts, so polling waits for that run and not the previous one.
  const [waitingSince, setWaitingSince] = useState<number | null>(null)

  const fail = (err: unknown, fallback: string) => setError(err instanceof Error ? err.message : fallback)

  useEffect(() => {
    api
      .getFind()
      .then((s) => {
        setStatus(s)
        setFilter(s.filter)
        setTranslatedTopic(s.filter.topic)
      })
      .catch((err) => fail(err, 'Không thể tải bộ lọc.'))
  }, [])

  const scanning = waitingSince !== null || Boolean(status?.scanning)

  useEffect(() => {
    if (!scanning) return
    const timer = window.setInterval(() => {
      api
        .getFind()
        .then((s) => {
          setStatus(s)
          if (!s.scanning && (waitingSince === null || s.last_run > waitingSince)) setWaitingSince(null)
        })
        .catch((err) => {
          setWaitingSince(null)
          fail(err, 'Mất kết nối khi đang quét.')
        })
    }, 2000)
    return () => window.clearInterval(timer)
  }, [scanning, waitingSince])

  const save = useCallback(async (next: FindFilter) => {
    setFilter(next)
    setError(null)
    try {
      setStatus(await api.saveFind(next))
    } catch (err) {
      fail(err, 'Không thể lưu bộ lọc.')
    }
  }, [])

  if (!filter || !status) {
    return error ? (
      <p role="alert" className="text-sm text-rose-300">{error}</p>
    ) : (
      <div className="flex items-center justify-center gap-2 py-20 text-sm text-zinc-400">
        <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" />
        <span>Đang tải bộ lọc...</span>
      </div>
    )
  }

  const needsTranslation = filter.topic.trim() !== '' && filter.topic.trim() !== translatedTopic.trim()

  async function run(interactive = false) {
    if (!filter || !status) return
    setBusy(true)
    setError(null)
    try {
      const saved = await api.saveFind(filter)
      await api.runFind(interactive)
      setWaitingSince(saved.last_run)
    } catch (err) {
      fail(err, 'Không thể bắt đầu tìm.')
    } finally {
      setBusy(false)
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (!filter) return
    if (!needsTranslation) return run()
    setBusy(true)
    setError(null)
    try {
      const { keywords } = await api.translateTopic(filter.topic)
      setTranslatedTopic(filter.topic)
      await save({ ...filter, keywords })
    } catch (err) {
      setTranslatedTopic(filter.topic) // let the person type Chinese keywords and search anyway
      fail(err, 'Chưa dịch được chủ đề.')
    } finally {
      setBusy(false)
    }
  }

  async function handleEdit(video: Video) {
    setOpeningId(video.id)
    setError(null)
    try {
      if (video.status === 'new' || video.status === 'error') await api.prepareVideo(video.id)
      onOpenEditor(video.id)
    } catch (err) {
      fail(err, 'Không thể mở biên tập.')
      setOpeningId(null)
      setPreview(null)
    }
  }

  const isNew = (v: Video) => status.last_run > 0 && Date.parse(v.created_at) >= status.last_run * 1000

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-white">Tìm video</h1>
        <p className="mt-1 text-sm text-zinc-400">
          Quét kênh đã lưu và toàn Douyin theo chủ đề. Video dọc được ưu tiên vì đăng Shorts được ngay.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="space-y-4 rounded-xl border border-white/[0.08] bg-[#121216] p-4">
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="find-topic" className={LABEL}>Chủ đề (tiếng Việt hoặc tiếng Trung, cách nhau bằng dấu phẩy)</label>
            <input
              id="find-topic"
              value={filter.topic}
              maxLength={200}
              placeholder="ẩm thực đường phố, mèo"
              onChange={(e) => setFilter({ ...filter, topic: e.target.value, ...(e.target.value.trim() ? {} : { keywords: '' }) })}
              className={FIELD}
            />
          </div>
          <div>
            <label htmlFor="find-keywords" className={LABEL}>Từ khoá tiếng Trung (sửa được, tối đa 5)</label>
            <input
              id="find-keywords"
              lang="zh"
              value={filter.keywords}
              placeholder="街头美食, 猫咪"
              onChange={(e) => setFilter({ ...filter, keywords: e.target.value })}
              className={FIELD}
            />
          </div>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="find-orientation" className={LABEL}>Khung hình</label>
            <select
              id="find-orientation"
              value={filter.orientation}
              onChange={(e) => void save({ ...filter, orientation: e.target.value as FindFilter['orientation'] })}
              className={FIELD}
            >
              <option value="prefer_portrait">Ưu tiên dọc</option>
              <option value="portrait">Chỉ dọc và vuông</option>
              <option value="any">Không ưu tiên</option>
            </select>
          </div>
          <div>
            <label htmlFor="find-likes" className={LABEL}>Lượt thích tối thiểu</label>
            <input
              id="find-likes"
              type="number"
              min={0}
              step={1000}
              value={filter.min_likes}
              onChange={(e) => setFilter({ ...filter, min_likes: Math.max(0, Math.round(Number(e.target.value)) || 0) })}
              onBlur={() => void save(filter)}
              className={FIELD}
            />
          </div>
          <div>
            <label htmlFor="find-duration" className={LABEL}>Thời lượng tối đa</label>
            <select
              id="find-duration"
              value={filter.max_duration_sec}
              onChange={(e) => void save({ ...filter, max_duration_sec: Number(e.target.value) })}
              className={FIELD}
            >
              <option value={60}>1 phút</option>
              <option value={180}>3 phút (giới hạn Shorts)</option>
              <option value={600}>10 phút</option>
              <option value={0}>Không giới hạn</option>
            </select>
          </div>
          <div>
            <label htmlFor="find-interval" className={LABEL}>Tự quét khi app đang mở</label>
            <select
              id="find-interval"
              value={filter.interval_hours}
              onChange={(e) => void save({ ...filter, interval_hours: Number(e.target.value) })}
              className={FIELD}
            >
              <option value={0}>Tắt</option>
              {[1, 3, 6, 12, 24].map((h) => (
                <option key={h} value={h}>Mỗi {h} giờ</option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.08] pt-4">
          <fieldset className="flex flex-wrap gap-4 text-sm text-zinc-200">
            <legend className="sr-only">Nguồn</legend>
            {([['channels', 'Kênh đã lưu'], ['douyin', 'Toàn Douyin']] as const).map(([key, label]) => (
              <label key={key} className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={filter[key]}
                  onChange={(e) => void save({ ...filter, [key]: e.target.checked })}
                  className="h-4 w-4 accent-amber-500"
                />
                {label}
              </label>
            ))}
          </fieldset>
          <button
            type="submit"
            disabled={busy || scanning}
            className="inline-flex items-center gap-2 rounded-lg bg-amber-500 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-amber-400 disabled:opacity-45"
          >
            {busy || scanning ? (
              <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" />
            ) : (
              <Search className="h-4 w-4" />
            )}
            {scanning ? 'Đang quét...' : needsTranslation ? 'Dịch sang tiếng Trung' : 'Tìm ngay'}
          </button>
        </div>
      </form>

      {error && (
        <div role="alert" className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {status.message && !scanning && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-[#121216] px-4 py-3 text-sm text-zinc-300"
        >
          <span>{status.message}</span>
          {status.needs_verification && (
            <button
              type="button"
              onClick={() => void run(true)}
              disabled={busy}
              className="inline-flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/20"
            >
              <ShieldAlert className="h-3.5 w-3.5" />
              Mở trình duyệt để xác minh và tìm tiếp
            </button>
          )}
        </div>
      )}

      {status.videos.length === 0 ? (
        <div className="rounded-xl border border-white/[0.08] bg-[#121216] px-6 py-16 text-center">
          <Film className="mx-auto h-10 w-10 text-zinc-600" />
          <p className="mt-3 text-sm font-medium text-zinc-300">Chưa có video nào phù hợp</p>
          <p className="mt-1 text-xs text-zinc-500">Bấm Tìm ngay, hoặc hạ lượt thích tối thiểu.</p>
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
          {status.videos.map((v) => {
            const title = v.th_title || v.title || `Douyin #${v.douyin_id}`
            return (
              <article key={v.id} className="flex flex-col overflow-hidden rounded-xl border border-white/[0.08] bg-[#121216]">
                <button
                  type="button"
                  onClick={() => setPreview(v)}
                  aria-label={`Xem trước ${title}`}
                  className="group relative aspect-[9/16] w-full bg-black focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-amber-400"
                >
                  {(v.preview_frame_url || v.cover_url) && (
                    <img src={v.preview_frame_url || v.cover_url} alt="" loading="lazy" className="h-full w-full object-contain" />
                  )}
                  <span className="absolute inset-0 flex items-center justify-center">
                    <span className="rounded-full bg-black/60 p-3 text-white transition-colors group-hover:bg-amber-500 group-hover:text-zinc-950">
                      <Play className="h-5 w-5" />
                    </span>
                  </span>
                  <span className="absolute left-2 top-2 flex gap-1 text-[11px] font-medium">
                    <span className="rounded bg-black/70 px-1.5 py-0.5 text-zinc-200">{orientationLabel(v)}</span>
                    {isNew(v) && <span className="rounded bg-amber-500 px-1.5 py-0.5 text-zinc-950">Mới</span>}
                  </span>
                </button>
                <div className="flex flex-1 flex-col justify-between gap-3 p-3">
                  <div>
                    <p className="text-xs text-zinc-400 tabular-nums">
                      {formatLikes(v.like_count)} thích · {formatDuration(v.duration_sec)}
                      {v.status !== 'new' && ` · ${STATUS_META[v.status]?.label ?? v.status}`}
                    </p>
                    <h2 title={v.title} className="mt-1 line-clamp-2 text-sm leading-snug text-zinc-100">{title}</h2>
                  </div>
                  <EditButton busy={openingId === v.id} disabled={openingId !== null} onClick={() => void handleEdit(v)} />
                </div>
              </article>
            )
          })}
        </div>
      )}

      {preview && (
        <PreviewDialog video={preview} onClose={() => setPreview(null)}>
          <EditButton busy={openingId === preview.id} disabled={openingId !== null} onClick={() => void handleEdit(preview)} />
        </PreviewDialog>
      )}
    </div>
  )
}

function EditButton({ busy, disabled, onClick }: { busy: boolean; disabled: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-zinc-50 px-3 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-white disabled:opacity-45"
    >
      {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" /> : <Edit3 className="h-3.5 w-3.5" />}
      Biên tập
    </button>
  )
}

function PreviewDialog({ video, onClose, children }: { video: Video; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    ref.current?.showModal()
  }, [])

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      onClick={(e) => e.target === ref.current && ref.current?.close()}
      aria-label="Xem trước video"
      className="m-auto w-fit max-w-[92vw] rounded-xl border border-white/[0.12] bg-[#121216] p-3 text-zinc-100 backdrop:bg-black/80"
    >
      <div className="mb-2 flex items-center justify-between gap-4">
        <p className="line-clamp-1 max-w-[60vw] text-sm">{video.th_title || video.title}</p>
        <button type="button" onClick={() => ref.current?.close()} aria-label="Đóng" className="rounded-md p-1.5 text-zinc-400 hover:bg-white/[0.08] hover:text-white">
          <X className="h-4 w-4" />
        </button>
      </div>
      {failed ? (
        <p role="alert" className="max-w-sm py-10 text-center text-sm text-rose-300">
          Không phát được video này. Video có thể đã bị gỡ hoặc Douyin đang chặn.
        </p>
      ) : (
        <video
          src={video.raw_media_url || `/api/videos/${video.id}/stream`}
          poster={video.preview_frame_url || video.cover_url || undefined}
          controls
          autoPlay
          playsInline
          onError={() => setFailed(true)}
          className="mx-auto max-h-[72vh] max-w-full bg-black"
        />
      )}
      <div className="mt-3">{children}</div>
    </dialog>
  )
}
