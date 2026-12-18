import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, Clapperboard, Heart, Loader2, Send } from 'lucide-react'
import { api, formatDuration, formatLikes } from '../api'
import type { FilmAddResult, FilmFilter, FilmStatus } from '../api'
import { LinkBox } from '../components/LinkBox'
import { SearchPanel } from '../components/SearchPanel'
import { SeriesPage } from './SeriesPage'
import { postedOn, resolutionLabel } from './MusicPage'

type FilmTab = 'series' | 'single'

/** Phim: AI short films with English subtitles, as whole series (Phim bộ) or single films (Phim lẻ). */
export function FilmsPage() {
  const [tab, setTab] = useState<FilmTab>('series')
  const tabs: { key: FilmTab; label: string }[] = [
    { key: 'series', label: 'Phim bộ' },
    { key: 'single', label: 'Phim lẻ' },
  ]
  return (
    <div className="space-y-5">
      <div role="tablist" aria-label="Loại phim" className="inline-flex rounded-lg border border-white/[0.08] bg-panel p-1">
        {tabs.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => setTab(t.key)}
            className={`rounded-md px-4 py-1.5 text-sm font-medium transition-colors ${
              tab === t.key ? 'bg-amber-400 text-zinc-950' : 'text-zinc-300 hover:bg-white/[0.06]'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'series' ? <SeriesPage base="/api/films/series" english /> : <SingleFilms />}
    </div>
  )
}

function SingleFilms() {
  const [status, setStatus] = useState<FilmStatus | null>(null)
  const [filter, setFilter] = useState<FilmFilter | null>(null)
  const [showAdded, setShowAdded] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [refused, setRefused] = useState<Record<string, string>>({})
  const [pending, setPending] = useState(false)
  const [adding, setAdding] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState<string | null>(null)

  const fail = (err: unknown, fallback: string) => setError(err instanceof Error ? err.message : fallback)

  const load = useCallback(async () => {
    const s = await api.getFilms(showAdded)
    setStatus(s)
    setFilter((f) => f ?? s.filter)
    return s
  }, [showAdded])

  useEffect(() => {
    load().catch((err) => fail(err, 'Không thể tải trang Phim lẻ.'))
  }, [load])

  const active = pending || Boolean(status?.scanning)
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => {
      load()
        .then((s) => {
          if (!s.scanning) setPending(false)
        })
        .catch((err) => {
          setPending(false)
          fail(err, 'Mất kết nối.')
        })
    }, 2000)
    return () => window.clearInterval(timer)
  }, [active, load])

  async function save(next: FilmFilter) {
    setFilter(next)
    setError(null)
    try {
      await api.saveFilms(next)
    } catch (err) {
      fail(err, 'Không thể lưu bộ lọc.')
    }
  }

  async function run(interactive: boolean) {
    setError(null)
    try {
      await api.runFilms(interactive)
      setPending(true)
    } catch (err) {
      fail(err, 'Không thể bắt đầu tìm.')
    }
  }

  function report(result: FilmAddResult) {
    setRefused((prev) => {
      const next = { ...prev, ...result.refused }
      for (const id of result.added) delete next[id]
      return next
    })
    setSelected((prev) => new Set([...prev].filter((id) => !result.added.includes(id) && !(id in result.refused))))
    const parts = []
    if (result.added.length) parts.push(`Đã đưa ${result.added.length} phim vào Kho video (sub tiếng Anh).`)
    const n = Object.keys(result.refused).length
    if (n) parts.push(`${n} phim không đưa được, xem lý do trên thẻ.`)
    setNotice(parts.join(' '))
  }

  async function addChosen() {
    const ids = [...selected]
    if (!ids.length) return
    setAdding(true)
    setError(null)
    try {
      report(await api.addFilms(ids))
      await load()
    } catch (err) {
      fail(err, 'Không thể đưa phim vào Kho video.')
    } finally {
      setAdding(false)
    }
  }

  async function addLink(url: string) {
    setError(null)
    const result = await api.addFilmLink(url)
    const reason = Object.values(result.refused)[0]
    if (reason) throw new Error(reason)
    report(result)
    await load()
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
  const chosen = items.filter((i) => selected.has(i.douyin_id) && !i.added)

  return (
    <div className="space-y-6 pb-24">
      <header>
        <h1 className="text-2xl font-semibold text-zinc-50">Phim lẻ AI</h1>
        <p className="mt-1 max-w-[70ch] text-sm text-zinc-400">
          Tìm phim ngắn AI đang hot trên Douyin. Phim bạn chọn được đưa vào Kho video và làm phụ đề tiếng Anh như
          mọi video khác.
        </p>
      </header>

      <SearchPanel
        filter={filter}
        onEdit={setFilter}
        onSave={(next) => void save(next)}
        busy={status.scanning || pending}
        scanning={status.scanning}
        onRun={(interactive) => void run(interactive)}
        message={status.message}
        needsVerification={status.needs_verification}
      />

      <LinkBox
        label="Dán link một phim Douyin"
        hint="Phim dán vào được đưa thẳng vào Kho video, sub tiếng Anh."
        onAdd={addLink}
      />

      {error && (
        <p role="alert" className="flex items-start gap-2 whitespace-pre-line rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          {error}
        </p>
      )}
      {notice && <p role="status" className="text-sm text-emerald-300">{notice}</p>}

      <div className="flex flex-wrap items-center gap-2">
        <label className="inline-flex items-center gap-2 text-xs text-zinc-300">
          <input type="checkbox" checked={showAdded} onChange={(e) => setShowAdded(e.target.checked)} />
          Hiện cả phim đã đưa vào Kho video
        </label>
        <span className="ml-auto text-xs text-zinc-500">{items.length} phim</span>
      </div>

      {items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-white/[0.1] px-6 py-14 text-center">
          <Clapperboard className="mx-auto h-8 w-8 text-zinc-600" />
          <p className="mt-3 text-sm text-zinc-300">Chưa có phim nào.</p>
          <p className="mt-1 text-[13px] text-zinc-500">Bấm “Tìm ngay”, hoặc dán link một phim ở ô trên.</p>
        </div>
      ) : (
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(240px,1fr))]">
          {items.map((item) => {
            const isSelected = selected.has(item.douyin_id)
            const reason = refused[item.douyin_id]
            return (
              <article
                key={item.douyin_id}
                className={`flex flex-col overflow-hidden rounded-lg border bg-panel ${isSelected ? 'border-amber-400/70' : 'border-white/[0.07]'}`}
              >
                <div className="relative aspect-[3/4] w-full overflow-hidden bg-zinc-950">
                  {item.cover_url && (
                    <img
                      src={item.cover_url}
                      alt=""
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className={`h-full w-full ${item.landscape ? 'object-contain' : 'object-cover'}`}
                    />
                  )}
                  <label className="absolute left-1.5 top-1.5 flex h-9 w-9 items-center justify-center rounded-md bg-black/45 backdrop-blur-sm">
                    <input
                      type="checkbox"
                      checked={isSelected}
                      disabled={item.added}
                      onChange={() => toggle(item.douyin_id)}
                      aria-label={`Chọn ${item.title || item.douyin_id}`}
                      className="h-4 w-4"
                    />
                  </label>
                  <span className="absolute right-1.5 top-1.5 rounded bg-black/65 px-1.5 py-0.5 text-[11px] font-semibold text-white">
                    {resolutionLabel(item.width, item.height)}
                  </span>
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
                    <span className="truncate text-zinc-400">{item.author}</span>
                    {item.create_time > 0 && <span className="shrink-0 text-zinc-500">đăng {postedOn(item.create_time)}</span>}
                    {item.added && <span className="ml-auto shrink-0 font-semibold text-emerald-300">Đã ở Kho video</span>}
                  </div>
                  <p className="line-clamp-2 text-sm text-zinc-100">{item.title}</p>
                  {reason && <p className="text-[12px] text-rose-300">{reason}</p>}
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
            onClick={() => void addChosen()}
            disabled={!chosen.length || adding}
            className="inline-flex items-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-300 disabled:opacity-40"
          >
            {adding ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <Send className="h-4 w-4" />}
            Đưa vào Kho video{chosen.length ? ` (${chosen.length})` : ''}
          </button>
          <span className="text-xs text-zinc-500">Phim vào Kho video với phụ đề tiếng Anh.</span>
        </div>
      </div>
    </div>
  )
}
