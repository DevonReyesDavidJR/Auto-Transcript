import { useState } from 'react'
import { Clapperboard, Film, ListVideo, Settings, SlidersHorizontal, Tv } from 'lucide-react'
import { SeriesPage } from './pages/SeriesPage'
import { ChannelsPage } from './pages/ChannelsPage'
import { EditorPage } from './pages/EditorPage'
import { FeedPage } from './pages/FeedPage'
import { SettingsPage } from './pages/SettingsPage'

type TabKey = 'series' | 'channels' | 'feed' | 'editor' | 'settings'

const NAV_ITEMS: { key: TabKey; label: string; icon: typeof Tv }[] = [
  { key: 'series', label: 'Series', icon: ListVideo },
  { key: 'channels', label: 'Kênh Douyin', icon: Tv },
  { key: 'feed', label: 'Kho Video', icon: Film },
  { key: 'editor', label: 'Biên tập Shorts', icon: SlidersHorizontal },
  { key: 'settings', label: 'Cài đặt', icon: Settings },
]

export function App() {
  const [activeTab, setActiveTab] = useState<TabKey>('series')
  const [feedChannelId, setFeedChannelId] = useState<number | null>(null)
  const [selectedVideoId, setSelectedVideoId] = useState<number | null>(null)

  function handleOpenFeed(channelId?: number) {
    setFeedChannelId(channelId ?? null)
    setActiveTab('feed')
  }

  function handleOpenEditor(videoId: number) {
    setSelectedVideoId(videoId)
    setActiveTab('editor')
  }

  return (
    <div className="min-h-screen w-full overflow-x-hidden bg-slate-950 text-slate-100">
      {/* Top Studio Header */}
      <header className="sticky top-0 z-40 border-b border-slate-800/90 bg-slate-950/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-3 sm:px-6 md:flex-row md:items-center md:justify-between lg:px-8">
          <button
            type="button"
            onClick={() => setActiveTab('channels')}
            className="flex items-center gap-2.5 text-left"
          >
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm shadow-indigo-500/30">
              <Clapperboard className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <div className="text-sm font-bold tracking-tight text-white">
                Douyin → Thai Shorts
              </div>
              <div className="text-[11px] text-slate-400">Local macOS Studio</div>
            </div>
          </button>

          <nav aria-label="Điều hướng chính" className="flex flex-wrap items-center gap-1.5">
            {NAV_ITEMS.map(({ key, label, icon: Icon }) => {
              const active = activeTab === key
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => {
                    if (key === 'feed') setFeedChannelId(null)
                    setActiveTab(key)
                  }}
                  aria-current={active ? 'page' : undefined}
                  className={`inline-flex items-center gap-2 rounded-xl px-3.5 py-2 text-xs font-semibold transition sm:text-sm ${
                    active
                      ? 'bg-indigo-600 text-white shadow-sm'
                      : 'text-slate-300 hover:bg-slate-900 hover:text-white'
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{label}</span>
                </button>
              )
            })}
          </nav>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto w-full max-w-7xl px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
        {activeTab === 'series' && <SeriesPage />}
        {activeTab === 'channels' && (
          <ChannelsPage
            onOpenSettings={() => setActiveTab('settings')}
            onOpenFeed={handleOpenFeed}
            onOpenEditor={handleOpenEditor}
          />
        )}

        {activeTab === 'feed' && (
          <FeedPage
            initialChannelId={feedChannelId}
            onOpenEditor={handleOpenEditor}
          />
        )}

        {activeTab === 'editor' && (
          <EditorPage
            videoId={selectedVideoId}
            onSelectVideo={(id) => setSelectedVideoId(id)}
            onBackToFeed={() => setActiveTab('feed')}
          />
        )}

        {activeTab === 'settings' && <SettingsPage />}
      </main>
    </div>
  )
}

export default App
