import { useCallback, useEffect, useState } from 'react'
import { ChevronDown, ExternalLink, RefreshCw, TvMinimalPlay } from 'lucide-react'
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
  channel: string
  channel_title: string
  has_client: boolean
  privacy: 'private' | 'public'
  enabled: boolean
  scanning: boolean
  scan_message: string
  message: string
  next: (Mix & Episode) | null
  published: number
  mixes: Mix[]
}
const link = 'font-medium text-amber-300 underline hover:text-amber-200'
const panel = 'rounded-xl border border-white/[0.08] bg-[#121216] p-5'
const button = 'inline-flex items-center justify-center gap-2 rounded-lg border border-white/[0.12] bg-white/[0.04] px-3 py-2 text-sm font-medium text-zinc-100 transition-colors hover:bg-white/[0.08] disabled:opacity-45'
const primary = 'inline-flex items-center justify-center gap-2 rounded-lg bg-zinc-50 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-white disabled:opacity-45'

export function SeriesPage() {
  const [studio, setStudio] = useState<Studio>()
  const [videos, setVideos] = useState<Video[]>([])
  const [seed, setSeed] = useState('')
  const [expanded, setExpanded] = useState('')
  const [episodes, setEpisodes] = useState<Episode[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [privacy, setPrivacy] = useState('private')
  const [interactive, setInteractive] = useState(false)
  const refresh = useCallback(async () => {
    const data = await request<Studio>('/api/series')
    setStudio(data)
    return data
  }, [])
  useEffect(() => {
    request<Studio>('/api/series').then(data => {
      setStudio(data)
      setPrivacy(data.privacy)
    }).catch(e => setError(e.message))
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
      const result = await refresh()
      if (path === 'connect' || path === 'run') setPrivacy(result.privacy)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thực hiện được thao tác.')
    } finally {
      setBusy('')
    }
  }

  const clientFile = (
    <input aria-label="Chọn tệp JSON OAuth Desktop" className="sr-only" type="file" accept=".json" disabled={Boolean(busy)}
      onChange={async e => {
        const file = e.target.files?.[0]
        e.target.value = ''
        if (file) await act('connect', { client_json: await file.text() })
      }} />
  )

  if (!studio) return <p>{error || 'Đang tải danh sách series…'}</p>
  const { channel, enabled, scanning, mixes, next } = studio
  const waiting = Boolean(busy)
  return (
    <div className="space-y-5 text-slate-100">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Series ẩm thực Trung Quốc</h1>
          <p className="mt-1 text-sm text-slate-400">Duyệt từng bộ để tự động gắn phụ đề tiếng Thái và đăng theo thứ tự tập.</p>
        </div>
        {channel ? (
          <span className="inline-flex items-center gap-2 text-sm font-medium">
            <TvMinimalPlay className="text-red-400" size={19} />{studio.channel_title}
          </span>
        ) : studio.has_client ? (
          <div className="flex flex-wrap items-center gap-3">
            <label className="cursor-pointer text-xs text-slate-400 underline focus-within:text-white">Dùng tệp OAuth khác{clientFile}</label>
            <button type="button" className={primary} disabled={waiting} onClick={() => act('connect', {})}>
              <TvMinimalPlay size={19} />{busy === 'connect' ? 'Đang chờ Google…' : 'Đăng nhập bằng Google'}
            </button>
          </div>
        ) : null}
      </header>
      {!channel && !studio.has_client && (
        <section className={panel}>
          <h2 className="font-semibold">Kết nối YouTube, chỉ thiết lập một lần</h2>
          <p className="mt-1 text-sm text-slate-400">Google yêu cầu mỗi app có mã đăng ký riêng. Lần sau bạn chỉ cần bấm Đăng nhập bằng Google.</p>
          <ol className="mt-3 list-decimal space-y-1.5 pl-5 text-sm text-slate-300">
            <li><a className={link} target="_blank" rel="noreferrer" href="https://console.cloud.google.com/apis/library/youtube.googleapis.com">Mở YouTube Data API v3</a>, tạo dự án nếu chưa có, rồi bấm Enable.</li>
            <li><a className={link} target="_blank" rel="noreferrer" href="https://console.cloud.google.com/auth/overview">Mở Google Auth Platform</a>, chọn đối tượng External và thêm Gmail của kênh vào Test users.</li>
            <li><a className={link} target="_blank" rel="noreferrer" href="https://console.cloud.google.com/auth/clients">Mở Clients</a>, tạo client loại Desktop app và tải tệp JSON.</li>
            <li>Chọn tệp đó ở đây. Trang đăng nhập Google sẽ tự mở.</li>
          </ol>
          <label className={primary + ' mt-4 cursor-pointer focus-within:ring-2 focus-within:ring-white'}>
            <TvMinimalPlay size={19} />{busy === 'connect' ? 'Đang chờ Google…' : 'Chọn tệp JSON và đăng nhập Google'}{clientFile}
          </label>
        </section>
      )}
      {error && <p role="alert" className="rounded-xl bg-rose-950 p-3 text-sm text-rose-200">{error}</p>}
      <section className={panel}>
        <div className="flex flex-wrap items-center justify-between gap-5">
          <div>
            <p className="text-sm text-slate-400">Đã đăng hôm nay</p>
            <p className="mt-1 text-2xl font-bold tabular-nums">{studio.published} <span className="text-slate-500">/ 10</span></p>
          </div>
          <div className="min-w-44 flex-1">
            <p className="text-sm text-slate-400">{enabled ? 'Đang chạy' : 'Tự động đăng đang tắt'}</p>
            <p className="mt-1 font-semibold">{next ? `${next.title} · Tập ${next.number}` : 'Chưa có tập tiếp theo hôm nay'}</p>
          </div>
          {channel && <div className="flex flex-wrap gap-2">
            <select aria-label="Chế độ đăng" disabled={enabled || waiting} value={privacy}
              onChange={e => setPrivacy(e.target.value)} className="rounded-xl bg-slate-950 p-2 text-sm">
              <option value="private">Riêng tư</option><option value="public">Công khai</option>
            </select>
            <button className={primary} disabled={waiting}
              onClick={() => act('run', {channel, enabled: !enabled, privacy})}>
              {enabled ? 'Tạm dừng' : 'Bật tự động đăng'}
            </button>
            <button className={button} disabled={waiting || enabled}
              onClick={() => act('disconnect', { channel, enabled: false })}>Ngắt kết nối</button>
          </div>}
        </div>
        <p className="mt-4 break-words text-sm text-slate-400">{channel ? studio.message :
          'Kết nối YouTube để duyệt series và bật tự động đăng.'}</p>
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
              <p className="mt-1 text-sm text-slate-400">{m.author} · {m.known}/{m.total || '?'} tập đã tìm thấy · {m.done} đã đăng</p>
              {m.issue && <p className="text-sm text-amber-300">{m.issue}</p>}
            </div>
            <div className="flex flex-wrap gap-2">
              <button className={button} onClick={() => {
                setEpisodes([])
                setExpanded(expanded === m.mix_id ? '' : m.mix_id)
              }}><ChevronDown size={15}/>Danh sách tập</button>
              <button disabled={scanning || waiting} className={button} onClick={() => act(m.mix_id + '/sync', { interactive })}>Quét tập</button>
              <button className={m.approved ? button : primary} disabled={waiting || !channel}
                onClick={() => act(m.mix_id + '/approval', {channel, approved: !m.approved})}>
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
