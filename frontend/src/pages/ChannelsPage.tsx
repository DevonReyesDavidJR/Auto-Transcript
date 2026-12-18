import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Tv,
} from 'lucide-react'
import { ApiError, api, formatDuration, formatLikes } from '../api'
import type { Channel } from '../api'

interface ChannelsPageProps {
  onOpenSettings: () => void
  onOpenFeed: (channelId?: number) => void
  onOpenEditor: (videoId: number) => void
}

export function ChannelsPage({
  onOpenSettings,
  onOpenFeed,
  onOpenEditor,
}: ChannelsPageProps) {
  const [channels, setChannels] = useState<Channel[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [authError, setAuthError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // Cookie health
  const [cookieHealth, setCookieHealth] = useState<'unknown' | 'checking' | 'ok' | 'fail'>('unknown')
  const [cookieProvider, setCookieProvider] = useState<string>('cookie')

  // Add channel form
  const [name, setName] = useState('')
  const [profileUrl, setProfileUrl] = useState('')
  const [minLikes, setMinLikes] = useState(50000)
  const [maxDuration, setMaxDuration] = useState(0)
  const [addingChannel, setAddingChannel] = useState(false)

  const [editingChannel, setEditingChannel] = useState<Channel | null>(null)
  const formRef = useRef<HTMLFormElement>(null)

  function editFilters(channel: Channel) {
    setEditingChannel(channel)
    setName(channel.name)
    setProfileUrl(channel.profile_url)
    setMinLikes(channel.min_likes)
    setMaxDuration(channel.max_duration_sec)
    formRef.current?.scrollIntoView({ block: 'center' })
    formRef.current?.querySelector<HTMLInputElement>('#ch-likes')?.focus()
  }

  function resetForm() {
    setEditingChannel(null)
    setName('')
    setProfileUrl('')
    setMinLikes(50000)
    setMaxDuration(0)
  }

  // Single video fallback
  const [singleUrl, setSingleUrl] = useState('')
  const [addingSingle, setAddingSingle] = useState(false)

  // Scan state
  const [scanningId, setScanningId] = useState<number | null>(null)
  const [scanningAll, setScanningAll] = useState(false)
  const [hasMoreMap, setHasMoreMap] = useState<Record<number, boolean>>({})

  async function loadInitial() {
    setLoading(true)
    setError(null)
    try {
      const [chList, settings] = await Promise.all([api.listChannels(), api.getSettings()])
      setChannels(chList)
      setCookieProvider(settings.douyin_provider)
      const initialHasMore: Record<number, boolean> = {}
      for (const ch of chList) {
        initialHasMore[ch.id] = Boolean(ch.next_cursor)
      }
      setHasMoreMap(initialHasMore)
      if (settings.douyin_provider === 'cookie' && !settings.douyin_cookie.trim()) {
        setCookieHealth('fail')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể tải danh sách kênh.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadInitial()
  }, [])

  async function handleCheckCookie() {
    setCookieHealth('checking')
    setAuthError(null)
    try {
      const res = await api.testDouyinCookie()
      setCookieHealth(res.ok ? 'ok' : 'fail')
      if (!res.ok) {
        setAuthError('Kết nối Douyin không thành công. Hãy kiểm tra lại Cookie hoặc API key trong Cài đặt.')
      }
    } catch (err) {
      setCookieHealth('fail')
      if (err instanceof ApiError) {
        setAuthError(err.detail)
      } else {
        setAuthError('Không thể kiểm tra kết nối Douyin.')
      }
    }
  }

  async function handleAddChannel(e: FormEvent) {
    e.preventDefault()
    if (!name.trim() || !profileUrl.trim()) return
    setAddingChannel(true)
    setError(null)
    setNotice(null)
    try {
      const created = await api.createChannel({
        name: name.trim(),
        profile_url: profileUrl.trim(),
        min_likes: Math.max(0, Number(minLikes) || 0),
        max_duration_sec: Math.max(0, Number(maxDuration) || 0),
      })
      setChannels((prev) => {
        const idx = prev.findIndex((c) => c.id === created.id)
        if (idx >= 0) {
          const copy = [...prev]
          copy[idx] = created
          return copy
        }
        return [created, ...prev]
      })
      setHasMoreMap((prev) => ({ ...prev, [created.id]: Boolean(created.next_cursor) }))
      resetForm()
      setNotice(`Đã lưu kênh "${created.name}".`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể thêm kênh.')
    } finally {
      setAddingChannel(false)
    }
  }

  async function handleDeleteChannel(channel: Channel) {
    setError(null)
    try {
      await api.deleteChannel(channel.id)
      setChannels((prev) => prev.filter((c) => c.id !== channel.id))
      setNotice(`Đã xóa kênh "${channel.name}".`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể xóa kênh.')
    }
  }

  async function handleScan(channel: Channel, loadMore: boolean, interactive = false) {
    setScanningId(channel.id)
    setError(null)
    setAuthError(null)
    setNotice(interactive ? 'Hãy giữ cửa sổ Douyin mở và hoàn tất xác minh nếu được yêu cầu. App sẽ tự tiếp tục quét.' : null)
    try {
      const res = await api.scanChannel(channel.id, loadMore, interactive)
      setHasMoreMap((prev) => ({ ...prev, [channel.id]: Boolean(res.has_more) }))
      setCookieHealth('ok')
      const refreshed = await api.listChannels()
      setChannels(refreshed)
      setNotice(
        `Kênh "${channel.name}": tìm thấy ${res.found} video đạt bộ lọc từ ${channel.min_likes.toLocaleString('vi-VN')} lượt thích${res.has_more ? ' (còn video cũ hơn)' : ''}. ${res.notice ?? ''}`,
      )
    } catch (err) {
      setNotice(null)
      if (err instanceof ApiError && err.status === 401) {
        setCookieHealth('fail')
        setAuthError(err.detail)
      } else {
        setError(err instanceof Error ? err.message : 'Quét kênh thất bại.')
      }
    } finally {
      setScanningId(null)
    }
  }

  async function handleScanAll() {
    if (channels.length === 0) return
    setScanningAll(true)
    setError(null)
    setAuthError(null)
    setNotice(null)
    try {
      const res = await api.scanAllChannels()
      const nextMap: Record<number, boolean> = { ...hasMoreMap }
      for (const item of res.results) {
        nextMap[item.channel_id] = Boolean(item.has_more)
      }
      setHasMoreMap(nextMap)
      setCookieHealth('ok')
      const refreshed = await api.listChannels()
      setChannels(refreshed)
      const notes = res.results.filter((item) => item.notice).map((item) =>
        `${channels.find((ch) => ch.id === item.channel_id)?.name ?? 'Kênh'} — ${item.notice}`,
      )
      setNotice([`Đã quét ${res.channels_scanned} kênh, thêm/cập nhật ${res.total_found} video.`, ...notes].join(' '))
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setCookieHealth('fail')
        setAuthError(err.detail)
      } else {
        setError(err instanceof Error ? err.message : 'Quét tất cả kênh thất bại.')
      }
    } finally {
      setScanningAll(false)
    }
  }

  async function handleAddSingleVideo(e: FormEvent) {
    e.preventDefault()
    if (!singleUrl.trim()) return
    setAddingSingle(true)
    setError(null)
    setAuthError(null)
    setNotice(null)
    try {
      const video = await api.addVideoFromUrl(singleUrl.trim())
      setSingleUrl('')
      setNotice(`Đã thêm video "${video.title || video.douyin_id}" vào Kho Video.`)
      onOpenEditor(video.id)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setCookieHealth('fail')
        setAuthError(err.detail)
      } else {
        setError(err instanceof Error ? err.message : 'Không thể lấy thông tin video từ đường dẫn này.')
      }
    } finally {
      setAddingSingle(false)
    }
  }

  return (
    <div className="space-y-6">
      {/* Header Row */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Kênh Douyin theo dõi</h1>
          <p className="mt-1 text-sm text-slate-400">
            Quét tối đa 30 bài mỗi lượt, tự động bỏ bài ảnh và lọc theo lượt thích &amp; thời lượng.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Cookie Health Badge */}
          <button
            type="button"
            onClick={handleCheckCookie}
            disabled={cookieHealth === 'checking'}
            className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition ${
              cookieHealth === 'ok'
                ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/20'
                : cookieHealth === 'fail'
                  ? 'border-amber-500/40 bg-amber-500/15 text-amber-300 hover:bg-amber-500/20'
                  : 'border-white/[0.1] bg-panel text-zinc-300 hover:border-white/20'
            }`}
          >
            {cookieHealth === 'checking' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : cookieHealth === 'ok' ? (
              <ShieldCheck className="h-3.5 w-3.5" />
            ) : (
              <ShieldAlert className="h-3.5 w-3.5" />
            )}
            <span>
              {cookieProvider === 'api' ? 'Douyin API: ' : 'Cookie Douyin: '}
              {cookieHealth === 'ok'
                ? 'Hoạt động tốt'
                : cookieHealth === 'fail'
                  ? 'Cần cập nhật'
                  : cookieHealth === 'checking'
                    ? 'Đang kiểm tra...'
                    : 'Kiểm tra kết nối'}
            </span>
          </button>

          <button
            type="button"
            onClick={handleScanAll}
            disabled={scanningAll || channels.length === 0}
            className="inline-flex items-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:cursor-not-allowed disabled:opacity-45"
          >
            <RefreshCw className={`h-4 w-4 ${scanningAll ? 'animate-spin' : ''}`} />
            <span>{scanningAll ? 'Đang quét tất cả...' : 'Quét tất cả'}</span>
          </button>
        </div>
      </div>

      {/* Banners */}
      {authError && (
        <div className="flex flex-col gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm text-amber-200 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>{authError}</span>
          </div>
          <button
            type="button"
            onClick={onOpenSettings}
            className="shrink-0 rounded-lg bg-amber-400 px-3 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-amber-300"
          >
            Mở Cài đặt Cookie
          </button>
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {notice && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3.5 text-sm text-emerald-200">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
            <span>{notice}</span>
          </div>
          <button
            type="button"
            onClick={() => onOpenFeed()}
            className="shrink-0 text-xs font-semibold text-emerald-300 underline-offset-2 hover:underline"
          >
            Xem Kho Video
          </button>
        </div>
      )}

      {/* Forms Grid: Add Channel + Single Video Fallback */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <form
          ref={formRef}
          onSubmit={handleAddChannel}
          className="rounded-xl border border-white/[0.08] bg-panel p-5 lg:col-span-2"
        >
          <div className="mb-4 flex items-center gap-2">
            <Tv className="h-4 w-4 text-indigo-400" />
            <h2 className="text-base font-semibold text-white">{editingChannel ? `Sửa bộ lọc · ${editingChannel.name}` : 'Thêm kênh Douyin'}</h2>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="ch-name" className="mb-1.5 block text-xs font-medium text-slate-300">
                Tên kênh
              </label>
              <input
                readOnly={Boolean(editingChannel)}
                id="ch-name"
                type="text"
                required
                placeholder="VD: Bếp Trung Hoa Shorts"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              />
            </div>

            <div>
              <label htmlFor="ch-url" className="mb-1.5 block text-xs font-medium text-slate-300">
                Link trang cá nhân Douyin
              </label>
              <input
                readOnly={Boolean(editingChannel)}
                id="ch-url"
                type="url"
                required
                placeholder="https://www.douyin.com/user/..."
                value={profileUrl}
                onChange={(e) => setProfileUrl(e.target.value)}
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              />
            </div>

            <div>
              <label htmlFor="ch-likes" className="mb-1.5 block text-xs font-medium text-slate-300">
                Lượt thích tối thiểu
              </label>
              <input
                id="ch-likes"
                type="number"
                min={0}
                step={1}
                value={minLikes}
                onChange={(e) => setMinLikes(Number(e.target.value))}
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white tabular-nums focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              />
            </div>

            <div>
              <label htmlFor="ch-dur" className="mb-1.5 block text-xs font-medium text-slate-300">
                Thời lượng tối đa (giây, 0 = không giới hạn)
              </label>
              <input
                id="ch-dur"
                type="number"
                min={0}
                value={maxDuration}
                onChange={(e) => setMaxDuration(Number(e.target.value))}
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white tabular-nums focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              />
            </div>
          </div>

          <div className="mt-4 flex justify-end gap-2">
            {editingChannel && (
              <button type="button" disabled={addingChannel} onClick={resetForm} className="px-3 text-sm text-slate-300">
                Hủy
              </button>
            )}
            <button
              type="submit"
              disabled={addingChannel}
              className="inline-flex items-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:opacity-45"
            >
              {addingChannel ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
              <span>{editingChannel ? 'Lưu bộ lọc' : 'Lưu kênh'}</span>
            </button>
          </div>
        </form>

        {/* Single Video Fallback */}
        <form
          onSubmit={handleAddSingleVideo}
          className="flex flex-col justify-between rounded-xl border border-white/[0.08] bg-panel p-5"
        >
          <div>
            <div className="mb-2 flex items-center gap-2">
              <Link2 className="h-4 w-4 text-emerald-400" />
              <h2 className="text-base font-semibold text-white">Dán link video lẻ</h2>
            </div>
            <p className="mb-4 text-xs leading-relaxed text-slate-400">
              Dùng khi muốn xử lý nhanh 1 video Douyin bất kỳ mà không cần thêm kênh vào danh sách theo dõi.
            </p>
            <label htmlFor="single-video-url" className="mb-1.5 block text-xs font-medium text-slate-300">
              Link video Douyin (v.douyin.com hoặc /video/...)
            </label>
            <input
              id="single-video-url"
              type="url"
              required
              placeholder="https://www.douyin.com/video/..."
              value={singleUrl}
              onChange={(e) => setSingleUrl(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/30"
            />
          </div>

          <button
            type="submit"
            disabled={addingSingle}
            className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-amber-400 px-4 py-2 text-sm font-medium text-zinc-950 transition hover:bg-amber-300 disabled:opacity-50"
          >
            {addingSingle ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
            <span>{addingSingle ? 'Đang lấy video...' : 'Thêm & Mở biên tập'}</span>
          </button>
        </form>
      </div>

      {/* Channels List */}
      <div className="overflow-hidden rounded-xl border border-white/[0.08] bg-panel">
        <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-3.5">
          <h2 className="text-sm font-semibold text-white">
            Danh sách kênh ({channels.length})
          </h2>
          <span className="text-xs text-slate-400">Tối đa 30 bài mỗi lượt</span>
        </div>

        {loading ? (
          <div className="flex items-center justify-center gap-2 py-12 text-sm text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span>Đang tải danh sách kênh...</span>
          </div>
        ) : channels.length === 0 ? (
          <div className="px-5 py-12 text-center text-sm text-slate-400">
            Chưa có kênh Douyin nào. Hãy thêm kênh ở biểu mẫu phía trên hoặc dán link video lẻ để bắt đầu.
          </div>
        ) : (
          <div className="divide-y divide-slate-800/80">
            {channels.map((ch) => {
              const isScanning = scanningId === ch.id || scanningAll
              const canLoadMore = hasMoreMap[ch.id] ?? Boolean(ch.next_cursor)
              return (
                <div
                  key={ch.id}
                  className="flex flex-col gap-3 px-5 py-4 transition hover:bg-slate-800/30 md:flex-row md:items-center md:justify-between"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onOpenFeed(ch.id)}
                        className="truncate text-left text-sm font-semibold text-white hover:text-indigo-300"
                      >
                        {ch.name}
                      </button>
                      <span className="rounded-md border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[11px] text-slate-300 tabular-nums">
                        ≥ {formatLikes(ch.min_likes)} thích
                      </span>
                      <span className="rounded-md border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[11px] text-slate-300 tabular-nums">
                        {ch.max_duration_sec > 0 ? `≤ ${formatDuration(ch.max_duration_sec)}` : 'Không giới hạn thời lượng'}
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400">
                      <a
                        href={ch.profile_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex max-w-full items-center gap-1 truncate hover:text-slate-200"
                      >
                        <span className="truncate">{ch.profile_url}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                      <span>
                        Quét gần nhất:{' '}
                        {ch.last_scanned_at
                          ? new Date(ch.last_scanned_at).toLocaleString('vi-VN')
                          : 'Chưa quét'}
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={isScanning || addingChannel}
                      onClick={() => editFilters(ch)}
                      className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                    >
                      Sửa bộ lọc
                    </button>
                    <button
                      type="button"
                      onClick={() => handleScan(ch, false)}
                      disabled={isScanning}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] px-3 py-1.5 text-xs font-semibold text-zinc-100 transition-colors hover:border-amber-400/60 hover:text-amber-200 disabled:opacity-45"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${isScanning ? 'animate-spin' : ''}`} />
                      <span>Quét ngay</span>
                    </button>

                    {cookieProvider === 'cookie' && (
                      <button
                        type="button"
                        disabled={scanningId !== null || scanningAll}
                        onClick={() => handleScan(ch, false, true)}
                        className="rounded-lg border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-40"
                      >
                        Quét trong trình duyệt
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => handleScan(ch, true)}
                      disabled={isScanning || !canLoadMore}
                      title={canLoadMore ? 'Quét trang video cũ hơn' : 'Chưa có trang tiếp theo'}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-slate-600 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <span>Tải thêm</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => handleDeleteChannel(ch)}
                      disabled={isScanning}
                      aria-label={`Xóa kênh ${ch.name}`}
                      className="inline-flex items-center justify-center rounded-lg border border-white/[0.08] p-1.5 text-zinc-400 transition-colors hover:border-rose-500/40 hover:bg-rose-500/10 hover:text-rose-400 disabled:opacity-40"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
