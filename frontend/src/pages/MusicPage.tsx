import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { AlertTriangle, Download, FolderOpen, Heart, Loader2, Music2, Play, ShieldAlert, X } from 'lucide-react'
import { api, formatDuration, formatLikes } from '../api'
import type { MusicAi, MusicFilter, MusicItem, MusicStatus } from '../api'

const FIELD =
  'w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none'
const LABEL = 'mb-1.5 block text-xs font-medium text-zinc-300'
const CHIP = 'rounded-full border px-3 py-1 text-xs font-medium transition-colors'

/** The usual name for a video's resolution, from its shorter side. */
export function resolutionLabel(width: number, height: number): string {
  const short = Math.min(width, height)
  if (!short) return '?'
  if (short >= 2160) return '4K'
  if (short >= 1440) return '2K'
  if (short >= 1080) return '1080p'
  return `${short}p`
}

function postedOn(unix: number): string {
  if (!unix) return ''
  const d = new Date(unix * 1000)
  return `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}`
}

const STATE: Record<MusicItem['status'], { label: string; tone: string } | null> = {
  new: null,
  queued: { label: 'Chờ tải', tone: 'text-zinc-300' },
  downloading: { label: 'Đang tải', tone: 'text-amber-300' },
  converting: { label: 'Đang chuyển 16:9', tone: 'text-amber-300' },
  done: { label: 'Đã tải', tone: 'text-emerald-300' },
  error: { label: 'Lỗi', tone: 'text-rose-300' },
}

export function MusicPage() {
  const [status, setStatus] = useState<MusicStatus | null>(null)
  const [filter, setFilter] = useState<MusicFilter | null>(null)
  const [ai, setAi] = useState<MusicAi>('all')
  const [showDownloaded, setShowDownloaded] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [names, setNames] = useState<Record<string, string>>({})
  const [newKeyword, setNewKeyword] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const fail = (err: unknown, fallback: string) => setError(err instanceof Error ? err.message : fallback)

  const load = useCallback(async () => {
    const s = await api.getMusic(showDownloaded, ai)
    setStatus(s)
    setFilter((f) => f ?? s.filter)
    return s
  }, [showDownloaded, ai])

  useEffect(() => {
    load().catch((err) => fail(err, 'Không thể tải trang Nhạc Trung.'))
  }, [load])

  const active = pending || Boolean(status?.scanning || status?.downloading)

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => {
      load()
        .then((s) => {
          if (!s.scanning && !s.downloading) setPending(false)
        })
        .catch((err) => {
          setPending(false)
          fail(err, 'Mất kết nối.')
        })
    }, 2000)
    return () => window.clearInterval(timer)
  }, [active, load])

  async function save(next: MusicFilter) {
    setFilter(next)
    setError(null)
    try {
      await api.saveMusic(next)
    } catch (err) {
      fail(err, 'Không thể lưu bộ lọc.')
    }
  }

  function addKeyword(e: FormEvent) {
    e.preventDefault()
    const word = newKeyword.trim()
    if (!filter || !word || filter.keywords.includes(word)) return
    setNewKeyword('')
    void save({ ...filter, keywords: [...filter.keywords, word] })
  }

  async function run(interactive: boolean) {
    setError(null)
    try {
      await api.runMusic(interactive)
      setPending(true)
    } catch (err) {
      fail(err, 'Không thể bắt đầu tìm.')
    }
  }

  async function download() {
    const ids = (status?.items ?? []).filter((i) => selected.has(i.douyin_id)).map((i) => i.douyin_id)
    if (!ids.length) return
    setError(null)
    try {
      const chosen = Object.fromEntries(ids.filter((id) => names[id]?.trim()).map((id) => [id, names[id]]))
      await api.downloadMusic(ids, chosen)
      setSelected(new Set())
      setPending(true)
    } catch (err) {
      fail(err, 'Không thể bắt đầu tải.')
    }
  }

  async function rename(item: MusicItem) {
    const name = names[item.douyin_id]?.trim()
    if (!name || name === item.name) return
    try {
      const saved = await api.renameMusic(item.douyin_id, name)
      setStatus((s) => s && { ...s, items: s.items.map((i) => (i.douyin_id === saved.douyin_id ? saved : i)) })
    } catch (err) {
      fail(err, 'Không thể đổi tên.')
    }
  }

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      return next
    })
  }

  if (!filter || !status) {
    return error ? (
      <p role="alert" className="text-sm text-rose-300">{error}</p>
    ) : (
      <div className="flex items-center justify-center gap-2 py-20 text-sm text-zinc-400">
        <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" />
        <span>Đang tải...</span>
      </div>
    )
  }

  const items = status.items
  const chosen = items.filter((i) => selected.has(i.douyin_id) && i.status !== 'downloading' && i.status !== 'converting')

  return (
    <div className="space-y-6 pb-24">
      <header>
        <h1 className="text-2xl font-semibold text-zinc-50">Nhạc Trung</h1>
        <p className="mt-1 max-w-[70ch] text-sm text-zinc-400">
          Tìm video nhạc live và nhạc AI đang hot trên Douyin, tải bản nét nhất ở khung 16:9, đặt tên tiếng Trung.
          Video dọc được đặt giữa khung ngang trên nền mờ khi tải.
        </p>
      </header>

      <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-4">
        <div>
          <span className={LABEL}>Từ khoá tìm trên Douyin</span>
          <div className="flex flex-wrap items-center gap-1.5">
            {filter.keywords.map((word) => (
              <span key={word} className="inline-flex items-center gap-1 rounded-full bg-white/[0.07] py-1 pl-3 pr-1 text-xs text-zinc-100">
                {word}
                <button
                  type="button"
                  aria-label={`Bỏ từ khoá ${word}`}
                  onClick={() => void save({ ...filter, keywords: filter.keywords.filter((w) => w !== word) })}
                  className="rounded-full p-0.5 text-zinc-400 hover:bg-white/[0.1] hover:text-zinc-50"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </span>
            ))}
            <form onSubmit={addKeyword}>
              <input
                value={newKeyword}
                onChange={(e) => setNewKeyword(e.target.value)}
                placeholder="Thêm từ khoá, Enter"
                aria-label="Thêm từ khoá"
                className="w-44 rounded-full border border-white/[0.1] bg-canvas px-3 py-1 text-xs text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
              />
            </form>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <span className={LABEL}>Đăng trong</span>
            <div className="flex gap-1.5">
              {([7, 30] as const).map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => void save({ ...filter, days: d })}
                  className={`${CHIP} ${filter.days === d ? 'border-amber-400/70 bg-amber-400/15 text-amber-200' : 'border-white/[0.1] text-zinc-300 hover:bg-white/[0.05]'}`}
                >
                  {d} ngày
                </button>
              ))}
            </div>
          </div>
          <label>
            <span className={LABEL}>Lượt thích tối thiểu</span>
            <input
              type="number"
              min={0}
              step={1000}
              className={FIELD}
              value={filter.min_likes}
              onChange={(e) => setFilter({ ...filter, min_likes: Math.max(0, Number(e.target.value) || 0) })}
              onBlur={() => void save(filter)}
            />
          </label>
          <label>
            <span className={LABEL}>Dài từ (phút)</span>
            <input
              type="number"
              min={0}
              className={FIELD}
              value={Math.round(filter.min_duration_sec / 60)}
              onChange={(e) => setFilter({ ...filter, min_duration_sec: Math.max(0, Number(e.target.value) || 0) * 60 })}
              onBlur={() => void save(filter)}
            />
          </label>
          <label>
            <span className={LABEL}>Đến (phút, 0 = không giới hạn)</span>
            <input
              type="number"
              min={0}
              className={FIELD}
              value={Math.round(filter.max_duration_sec / 60)}
              onChange={(e) => setFilter({ ...filter, max_duration_sec: Math.max(0, Number(e.target.value) || 0) * 60 })}
              onBlur={() => void save(filter)}
            />
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void run(false)}
            disabled={status.scanning || pending}
            className="inline-flex items-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-300 disabled:opacity-50"
          >
            {status.scanning ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <Play className="h-4 w-4" />}
            {status.scanning ? 'Đang tìm…' : 'Tìm ngay'}
          </button>
          <button
            type="button"
            onClick={() => void run(true)}
            disabled={status.scanning || pending}
            className="inline-flex items-center gap-2 rounded-lg border border-white/[0.12] px-4 py-2 text-sm font-medium text-zinc-100 hover:bg-white/[0.06] disabled:opacity-50"
          >
            <ShieldAlert className="h-4 w-4" />
            Tìm thủ công (xác minh Douyin)
          </button>
          {status.message && (
            <p className={`text-sm ${status.needs_verification ? 'text-amber-300' : 'text-zinc-400'}`}>{status.message}</p>
          )}
        </div>
      </section>

      {error && (
        <p role="alert" className="flex items-start gap-2 whitespace-pre-line rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          {error}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {(
          [
            ['all', 'Tất cả'],
            ['no', 'Không AI'],
            ['only', 'Chỉ AI'],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setAi(key)}
            className={`${CHIP} ${ai === key ? 'border-amber-400/70 bg-amber-400/15 text-amber-200' : 'border-white/[0.1] text-zinc-300 hover:bg-white/[0.05]'}`}
          >
            {label}
          </button>
        ))}
        <label className="ml-2 inline-flex items-center gap-2 text-xs text-zinc-300">
          <input type="checkbox" checked={showDownloaded} onChange={(e) => setShowDownloaded(e.target.checked)} />
          Hiện cả video đã tải
        </label>
        <span className="ml-auto text-xs text-zinc-500">{items.length} video</span>
      </div>

      {items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-white/[0.1] px-6 py-14 text-center">
          <Music2 className="mx-auto h-8 w-8 text-zinc-600" />
          <p className="mt-3 text-sm text-zinc-300">Chưa có video nào.</p>
          <p className="mt-1 text-[13px] text-zinc-500">Bấm “Tìm ngay”. Nếu tìm được ít, hãy nới số ngày, lượt thích hoặc độ dài.</p>
        </div>
      ) : (
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(280px,1fr))]">
          {items.map((item) => {
            const state = STATE[item.status]
            const busy = item.status === 'downloading' || item.status === 'converting' || item.status === 'queued'
            const isSelected = selected.has(item.douyin_id)
            return (
              <article
                key={item.douyin_id}
                className={`flex flex-col overflow-hidden rounded-lg border bg-panel ${isSelected ? 'border-amber-400/70' : 'border-white/[0.07]'}`}
              >
                <div className="relative aspect-video w-full overflow-hidden bg-zinc-950">
                  {item.cover_url && (
                    <img
                      src={item.cover_url}
                      alt=""
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className={`h-full w-full ${item.landscape ? 'object-cover' : 'object-contain'}`}
                    />
                  )}
                  <label className="absolute left-1.5 top-1.5 flex h-9 w-9 items-center justify-center rounded-md bg-black/45 backdrop-blur-sm">
                    <input
                      type="checkbox"
                      checked={isSelected}
                      disabled={busy}
                      onChange={() => toggle(item.douyin_id)}
                      aria-label={`Chọn ${item.name}`}
                      className="h-4 w-4"
                    />
                  </label>
                  <div className="absolute right-1.5 top-1.5 flex gap-1">
                    {item.ai && <span className="rounded bg-sky-500/85 px-1.5 py-0.5 text-[11px] font-semibold text-white">AI</span>}
                    <span className="rounded bg-black/65 px-1.5 py-0.5 text-[11px] font-semibold text-white">
                      {resolutionLabel(item.width, item.height)}
                    </span>
                  </div>
                  <div className="absolute inset-x-0 bottom-0 flex items-center justify-between bg-gradient-to-t from-black/80 to-transparent px-2 pb-1.5 pt-6 text-[12px] text-zinc-100">
                    <span className="inline-flex items-center gap-1">
                      <Heart className="h-3.5 w-3.5" aria-hidden="true" />
                      {formatLikes(item.likes)}
                    </span>
                    <span>{formatDuration(item.duration_sec)}</span>
                  </div>
                </div>
                <div className="flex flex-1 flex-col gap-1.5 p-3">
                  <div className="flex items-center gap-2 text-[11.5px]">
                    <span className={item.landscape ? 'text-emerald-300' : 'text-amber-300'}>
                      {item.landscape ? 'Ngang' : 'Dọc → 16:9'}
                    </span>
                    {item.create_time > 0 && <span className="text-zinc-500">đăng {postedOn(item.create_time)}</span>}
                    {state && <span className={`ml-auto font-semibold ${state.tone}`}>{state.label}</span>}
                  </div>
                  <input
                    value={names[item.douyin_id] ?? item.name}
                    onChange={(e) => setNames((n) => ({ ...n, [item.douyin_id]: e.target.value }))}
                    onBlur={() => void rename(item)}
                    aria-label="Tên file"
                    disabled={busy}
                    className="w-full rounded-md border border-transparent bg-transparent px-1 py-0.5 text-sm font-semibold text-zinc-50 hover:border-white/[0.1] focus-visible:border-amber-400 focus-visible:outline-none"
                  />
                  <p className="line-clamp-2 px-1 text-[12px] text-zinc-500">{item.title}</p>
                  {item.status === 'error' && item.error && <p className="px-1 text-[12px] text-rose-300">{item.error}</p>}
                </div>
              </article>
            )
          })}
        </div>
      )}

      <div className="fixed inset-x-0 bottom-0 z-20 border-t border-white/[0.08] bg-canvas/95 backdrop-blur left-[68px] md:left-[208px] lg:left-[228px]">
        <div className="mx-auto flex max-w-[1360px] items-center gap-2 px-4 py-3 sm:px-6 lg:px-8">
          <button
            type="button"
            onClick={() => void download()}
            disabled={!chosen.length}
            className="inline-flex items-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-300 disabled:opacity-40"
          >
            <Download className="h-4 w-4" />
            {chosen.length ? `Tải về ${chosen.length} video` : 'Tải về'}
          </button>
          <button
            type="button"
            onClick={() => void api.openMusicFolder().catch((err) => fail(err, 'Không mở được thư mục.'))}
            className="inline-flex items-center gap-2 rounded-lg border border-white/[0.12] px-4 py-2 text-sm font-medium text-zinc-100 hover:bg-white/[0.06]"
          >
            <FolderOpen className="h-4 w-4" />
            Mở thư mục
          </button>
          {status.downloading && (
            <span className="inline-flex items-center gap-2 text-sm text-amber-300">
              <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" /> Đang tải…
            </span>
          )}
          <span className="ml-auto hidden truncate text-xs text-zinc-500 sm:block">{status.folder}</span>
        </div>
      </div>
    </div>
  )
}
