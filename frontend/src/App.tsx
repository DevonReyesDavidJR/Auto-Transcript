import { useCallback, useEffect, useState } from 'react'
import { Captions, Clapperboard, Film, ListVideo, Music2, PencilLine, Search, Settings, Tv } from 'lucide-react'
import { SeriesPage } from './pages/SeriesPage'
import { ChannelsPage } from './pages/ChannelsPage'
import { EditorPage } from './pages/EditorPage'
import { FeedPage } from './pages/FeedPage'
import { FindPage } from './pages/FindPage'
import { MusicPage } from './pages/MusicPage'
import { FilmsPage } from './pages/FilmsPage'
import { SettingsPage } from './pages/SettingsPage'
import { UpdateBanner } from './components/UpdateBanner'
import { LegacyNotice } from './components/LegacyNotice'
import { api } from './api'

type TabKey = 'find' | 'series' | 'music' | 'films' | 'channels' | 'feed' | 'editor' | 'settings'

interface NavItem {
  key: TabKey
  label: string
  hint: string
  icon: typeof Tv
}

// Grouped in the order the work happens: get videos, then turn them into Thai Shorts.
const NAV_GROUPS: { title: string; items: NavItem[] }[] = [
  {
    title: 'Lấy video',
    items: [
      { key: 'find', label: 'Tìm video', hint: 'Theo chủ đề', icon: Search },
      { key: 'channels', label: 'Kênh Douyin', hint: 'Theo dõi, link lẻ', icon: Tv },
      { key: 'series', label: 'Series', hint: 'Tự xuất theo tập', icon: ListVideo },
      { key: 'music', label: 'Nhạc Trung', hint: 'Live & AI, 16:9', icon: Music2 },
      { key: 'films', label: 'Phim', hint: 'Phim AI, sub Anh', icon: Clapperboard },
    ],
  },
  {
    title: 'Làm phụ đề',
    items: [
      { key: 'feed', label: 'Kho video', hint: 'Tải, dịch, xuất', icon: Film },
    ],
  },
]

const COUNT_POLL_MS = 15000

function useVideoCounts() {
  const [counts, setCounts] = useState({ review: 0, running: 0 })
  const load = useCallback(async () => {
    try {
      const videos = await api.listVideos()
      setCounts({
        review: videos.filter((v) => v.status === 'review_ready').length,
        running: videos.filter((v) => v.status === 'preparing' || v.status === 'rendering').length,
      })
    } catch {
      // The pages show their own errors.
    }
  }, [])
  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), COUNT_POLL_MS)
    return () => window.clearInterval(timer)
  }, [load])
  return counts
}

// The video open in the editor, so the sidebar can lead back to it.
// Read again on each tab change, so a title renamed in the editor shows up.
function useVideoTitle(videoId: number | null, tab: TabKey) {
  const [title, setTitle] = useState('')
  useEffect(() => {
    if (videoId === null) return setTitle('')
    let live = true
    api
      .getVideo(videoId)
      .then((v) => live && setTitle(v.th_title || v.title || `Video #${videoId}`))
      .catch(() => live && setTitle(`Video #${videoId}`))
    return () => {
      live = false
    }
  }, [videoId, tab])
  return title
}

function NavButton({
  item,
  active,
  onClick,
  badge,
}: {
  item: NavItem
  active: boolean
  onClick: () => void
  badge?: React.ReactNode
}) {
  const Icon = item.icon
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? 'page' : undefined}
      className={`group relative flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left transition-colors ${
        active ? 'bg-raised text-zinc-50' : 'text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100'
      }`}
    >
      {active && <span aria-hidden="true" className="absolute inset-y-2 left-0 w-[3px] rounded-full bg-amber-400" />}
      <Icon className={`h-4 w-4 shrink-0 ${active ? 'text-amber-400' : 'text-zinc-500 group-hover:text-zinc-300'}`} aria-hidden="true" />
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] font-medium leading-tight">{item.label}</span>
        <span className="hidden truncate text-[11px] leading-tight text-zinc-500 lg:block">{item.hint}</span>
      </span>
      {badge}
    </button>
  )
}

export function App() {
  const [activeTab, setActiveTab] = useState<TabKey>('channels')
  const [feedChannelId, setFeedChannelId] = useState<number | null>(null)
  const [selectedVideoId, setSelectedVideoId] = useState<number | null>(null)
  const counts = useVideoCounts()
  const editingTitle = useVideoTitle(selectedVideoId, activeTab)

  function handleOpenFeed(channelId?: number) {
    setFeedChannelId(channelId ?? null)
    setActiveTab('feed')
  }

  function handleOpenEditor(videoId: number) {
    setSelectedVideoId(videoId)
    setActiveTab('editor')
  }

  function go(key: TabKey) {
    if (key === 'feed') setFeedChannelId(null)
    setActiveTab(key)
  }

  const feedBadge =
    counts.review > 0 ? (
      <span
        title={`${counts.review} video chờ duyệt phụ đề`}
        className="rounded-full bg-sky-500/20 px-1.5 py-px text-[11px] font-semibold tabular-nums text-sky-300"
      >
        {counts.review}
      </span>
    ) : counts.running > 0 ? (
      <span title={`${counts.running} video đang xử lý`} className="relative flex h-2 w-2">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-60" />
        <span className="relative inline-flex h-2 w-2 rounded-full bg-amber-400" />
      </span>
    ) : null

  return (
    <div className="flex min-h-screen w-full bg-canvas text-zinc-100">
      <aside className="sticky top-0 flex h-screen w-[68px] shrink-0 flex-col border-r border-white/[0.06] bg-zinc-950 md:w-[208px] lg:w-[228px]">
        <button
          type="button"
          onClick={() => go('channels')}
          className="flex items-center gap-2.5 px-4 pb-5 pt-5 text-left"
        >
          <span aria-hidden="true" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-amber-400 text-zinc-950">
            <Captions className="h-[18px] w-[18px]" />
          </span>
          <span className="hidden min-w-0 md:block">
            <span className="block text-[13px] font-semibold leading-tight text-zinc-50">Douyin sang Thái</span>
            <span className="block text-[11px] leading-tight text-zinc-500">Phụ đề cho Shorts</span>
          </span>
        </button>

        <nav aria-label="Điều hướng chính" className="flex-1 space-y-5 overflow-y-auto px-2">
          {NAV_GROUPS.map((group) => (
            <div key={group.title}>
              <p className="mb-1 hidden px-3 text-[11px] font-medium text-zinc-500 md:block">{group.title}</p>
              <div className="space-y-0.5">
                {group.items.map((item) => (
                  <NavButton
                    key={item.key}
                    item={item}
                    active={activeTab === item.key}
                    onClick={() => go(item.key)}
                    badge={item.key === 'feed' ? <span className="hidden md:inline-flex">{feedBadge}</span> : undefined}
                  />
                ))}
                {group.items.some((item) => item.key === 'feed') && selectedVideoId !== null && (
                  <button
                    type="button"
                    onClick={() => setActiveTab('editor')}
                    aria-current={activeTab === 'editor' ? 'page' : undefined}
                    title={editingTitle ? `Đang sửa: ${editingTitle}` : 'Đang sửa'}
                    className={`relative ml-3 flex w-[calc(100%-0.75rem)] items-center gap-2 rounded-lg border-l border-white/10 py-1.5 pl-3 pr-2 text-left transition-colors ${
                      activeTab === 'editor' ? 'bg-raised text-zinc-50' : 'text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100'
                    }`}
                  >
                    {activeTab === 'editor' && (
                      <span aria-hidden="true" className="absolute inset-y-1.5 left-0 w-[3px] rounded-full bg-amber-400" />
                    )}
                    <PencilLine
                      className={`h-3.5 w-3.5 shrink-0 ${activeTab === 'editor' ? 'text-amber-400' : 'text-zinc-500'}`}
                      aria-hidden="true"
                    />
                    <span className="hidden min-w-0 flex-1 md:block">
                      <span className="block text-[11px] leading-tight text-zinc-500">Đang sửa</span>
                      <span className="block truncate text-[12px] font-medium leading-tight">{editingTitle || '…'}</span>
                    </span>
                  </button>
                )}
              </div>
            </div>
          ))}
        </nav>

        <div className="border-t border-white/[0.06] p-2">
          <NavButton
            item={{ key: 'settings', label: 'Cài đặt', hint: 'Cookie, AI, xuất', icon: Settings }}
            active={activeTab === 'settings'}
            onClick={() => go('settings')}
          />
        </div>
      </aside>

      <div className="min-w-0 flex-1">
        <UpdateBanner />
        {activeTab !== 'settings' && <LegacyNotice onOpen={() => setActiveTab('settings')} />}

        <main className="mx-auto w-full max-w-[1360px] px-4 py-6 sm:px-6 lg:px-8">
          {activeTab === 'find' && <FindPage onOpenEditor={handleOpenEditor} />}
          {activeTab === 'series' && <SeriesPage />}
          {activeTab === 'music' && <MusicPage />}
          {activeTab === 'films' && <FilmsPage />}
          {activeTab === 'channels' && (
            <ChannelsPage
              onOpenSettings={() => setActiveTab('settings')}
              onOpenFeed={handleOpenFeed}
              onOpenEditor={handleOpenEditor}
            />
          )}
          {activeTab === 'feed' && <FeedPage initialChannelId={feedChannelId} onOpenEditor={handleOpenEditor} />}
          {activeTab === 'editor' && (
            <EditorPage
              videoId={selectedVideoId}
              onSelectVideo={setSelectedVideoId}
              onBackToFeed={() => setActiveTab('feed')}
            />
          )}
          {activeTab === 'settings' && <SettingsPage />}
        </main>
      </div>
    </div>
  )
}

export default App
