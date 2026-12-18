import { useCallback, useEffect, useState } from 'react'
import { ChevronDown, ExternalLink, FolderOpen, RefreshCw } from 'lucide-react'
import { api, request } from '../api'
import type { Video } from '../api'

interface Mix {
  mix_id: string
  title: string
  author: string
  total: number
  known: number
  done: number
  approved: number
  issue: string
}
interface Episode {
  number: number
  douyin_id: string
  title: string
}
interface Studio {
  enabled: boolean
  outputs_dir: string
  scanning: boolean
  scan_message: string
  message: string
  next: (Mix & Episode) | null
  exported: number
  mixes: Mix[]
}
const panel = 'rounded-xl border border-white/[0.08] bg-panel p-5'
const button = 'inline-flex items-center justify-center gap-2 rounded-lg border border-white/[0.12] bg-white/[0.04] px-3 py-2 text-sm font-medium text-zinc-100 transition-colors hover:bg-white/[0.08] disabled:opacity-45'
const primary = 'inline-flex items-center justify-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:opacity-45'

export function SeriesPage() {
  const [studio, setStudio] = useState<Studio>()
  const [videos, setVideos] = useState<Video[]>([])
  const [seed, setSeed] = useState('')
  const [expanded, setExpanded] = useState('')
  const [episodes, setEpisodes] = useState<Episode[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [interactive, setInteractive] = useState(false)
  const refresh = useCallback(async () => {
    const data = await request<Studio>('/api/series')
    setStudio(data)
    return data
  }, [])
  useEffect(() => {
    refresh().catch(e => setError(e.message))
    api.listVideos().then(setVideos).catch(e => setError(e.message))
    const timer = setInterval(() => refresh().catch(e => setError(e.message)), 4000)
    return () => clearInterval(timer)
  }, [refresh])

  useEffect(() => {
    if (!expanded) return
    let current = true
    request<Episode[]>(`/api/series/${expanded}/episodes`)
      .then(rows => { if (current) setEpisodes(rows) })
      .catch(e => setError(e.message))
    return () => { current = false }
  }, [expanded, studio?.scanning, studio?.scan_message])

  async function act(path: string, payload: object) {
    setBusy(path)
    setError('')
    try {
      await request('/api/series/' + path, { method: 'POST', body: JSON.stringify(payload) })
      await refresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thực hiện được thao tác.')
    } finally {
      setBusy('')
    }
  }

  if (!studio) return <p>{error || 'Đang tải danh sách series…'}</p>
  const { enabled, scanning, mixes, next } = studio
  const waiting = Boolean(busy)
  return (
    <div className="space-y-5 text-slate-100">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Series ẩm thực Trung Quốc</h1>
          <p className="mt-1 text-sm text-slate-400">Duyệt từng bộ để tự động gắn phụ đề tiếng Thái và xuất video theo thứ tự tập.</p>
        </div>
      </header>
      {error && <p role="alert" className="rounded-xl bg-rose-950 p-3 text-sm text-rose-200">{error}</p>}
      <section className={panel}>
        <div className="flex flex-wrap items-center justify-between gap-5">
          <div>
            <p className="text-sm text-slate-400">Đã xuất hôm nay</p>
            <p className="mt-1 text-2xl font-bold tabular-nums">{studio.exported} <span className="text-slate-500">/ 10</span></p>
          </div>
          <div className="min-w-44 flex-1">
            <p className="text-sm text-slate-400">{enabled ? 'Đang chạy' : 'Tự động xuất đang tắt'}</p>
            <p className="mt-1 font-semibold">{next ? `${next.title} · Tập ${next.number}` : 'Chưa có tập tiếp theo hôm nay'}</p>
          </div>
          <button className={primary} disabled={waiting} onClick={() => act('run', { enabled: !enabled })}>
            {enabled ? 'Tạm dừng' : 'Bật tự động xuất'}
          </button>
        </div>
        <p className="mt-4 break-words text-sm text-slate-400">{studio.message || 'Duyệt ít nhất một bộ rồi bật tự động xuất.'}</p>
        <p className="mt-2 flex items-center gap-2 break-all text-xs text-slate-500">
          <FolderOpen size={14} className="shrink-0" />Video xuất ra thư mục {studio.outputs_dir}
        </p>
      </section>
      <section className={panel}>
        <div className="flex flex-wrap items-center gap-3">
          <select aria-label="Video nguồn" className="min-w-0 max-w-full flex-1 rounded-xl border border-slate-700 bg-slate-950 p-2.5 text-sm sm:min-w-60"
            value={seed} onChange={e => setSeed(e.target.value)}>
            <option value="">Tự chọn video từ kho để tìm tác giả mới</option>
            {videos.map(v => <option key={v.id} value={v.douyin_id}>{v.title.slice(0,60) || v.douyin_id}</option>)}
          </select>
          <label className="flex items-center gap-2 text-sm text-slate-300">
            <input type="checkbox" checked={interactive} onChange={e => setInteractive(e.target.checked)} />Mở trình duyệt để xác minh
          </label>
          <button className={primary} disabled={waiting || scanning} onClick={() => act('discover', { seed, interactive })}>
            <RefreshCw size={15} className={scanning ? 'animate-spin' : ''} />{scanning ? 'Đang quét…' : 'Tìm series'}
          </button>
        </div>
        {studio.scan_message && <p className="mt-3 break-words text-sm text-slate-300" role="status">{studio.scan_message}</p>}
      </section>
      <h2 className="font-semibold">Danh sách series ({mixes.length})</h2>
      {!mixes.length && <p className="text-sm text-slate-400">Chọn một video ẩm thực trong kho, sau đó bấm Tìm series.</p>}
      {mixes.map(m => (
        <article className={panel} key={m.mix_id}>
          <div className="flex flex-wrap items-center gap-4">
            <div className="min-w-[180px] flex-1">
              <a className="inline-flex items-center gap-2 font-semibold hover:text-indigo-300" target="_blank" rel="noreferrer"
                href={`https://www.douyin.com/collection/${m.mix_id}/1`}>{m.title}<ExternalLink size={14} /></a>
              <p className="mt-1 text-sm text-slate-400">{m.author} · {m.known}/{m.total || '?'} tập đã tìm thấy · {m.done} đã xuất</p>
              {m.issue && <p className="text-sm text-amber-300">{m.issue}</p>}
            </div>
            <div className="flex flex-wrap gap-2">
              <button className={button} onClick={() => {
                setEpisodes([])
                setExpanded(expanded === m.mix_id ? '' : m.mix_id)
              }}><ChevronDown size={15}/>Danh sách tập</button>
              <button disabled={scanning || waiting} className={button} onClick={() => act(m.mix_id + '/sync', { interactive })}>Quét tập</button>
              <button className={m.approved ? button : primary} disabled={waiting}
                onClick={() => act(m.mix_id + '/approval', { approved: !m.approved })}>
                {m.approved ? 'Thu hồi duyệt' : 'Duyệt bộ'}
              </button>
            </div>
          </div>
          {expanded === m.mix_id && <div className="mt-4 max-h-80 divide-y divide-slate-800 overflow-y-auto border-t border-slate-800 text-sm">
            {!episodes.length && <p className="mt-3 text-slate-400">Bấm Quét tập để lấy danh sách từ Douyin.</p>}
            {episodes.map(ep => <a className="flex items-center gap-4 py-3 hover:text-indigo-300"
              key={ep.number} target="_blank" rel="noreferrer" href={`https://www.douyin.com/video/${ep.douyin_id}`}>
              <span className="w-14 shrink-0 text-slate-400">Tập {ep.number}</span><span>{ep.title}</span>
            </a>)}
          </div>}
        </article>
      ))}
    </div>
  )
}
