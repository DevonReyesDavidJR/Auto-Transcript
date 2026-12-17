import { useState } from 'react'
import { Clapperboard, Film, ListVideo, Search, Settings, SlidersHorizontal, Tv } from 'lucide-react'
import { SeriesPage } from './pages/SeriesPage'
import { ChannelsPage } from './pages/ChannelsPage'
import { EditorPage } from './pages/EditorPage'
import { FeedPage } from './pages/FeedPage'
import { FindPage } from './pages/FindPage'
import { SettingsPage } from './pages/SettingsPage'
import { UpdateBanner } from './components/UpdateBanner'
import { LegacyNotice } from './components/LegacyNotice'

type TabKey = 'find' | 'series' | 'channels' | 'feed' | 'editor' | 'settings'

const NAV_ITEMS: { key: TabKey; label: string; icon: typeof Tv }[] = [
  { key: 'find', label: 'Tìm video', icon: Search },
  { key: 'series', label: 'Series', icon: ListVideo },
  { key: 'channels', label: 'Kênh Douyin', icon: Tv },
  { key: 'feed', label: 'Kho Video', icon: Film },
  { key: 'editor', label: 'Biên tập Sub', icon: SlidersHorizontal },
  { key: 'settings', label: 'Cài đặt', icon: Settings },
]

export function App() {
  const [activeTab, setActiveTab] = useState<TabKey>('channels')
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
    <div className="min-h-screen w-full overflow-x-hidden bg-[#0A0A0C] text-zinc-100">
      {/* Studio Workstation Top Bar */}
      <header className="sticky top-0 z-40 border-b border-white/[0.08] bg-[#0A0A0C]/95 backdrop-blur-md">
        <div className="mx-auto flex max-w-[1440px] flex-col gap-2.5 px-4 py-2.5 sm:px-6 md:flex-row md:items-center md:justify-between lg:px-8">
          <button
            type="button"
            onClick={() => setActiveTab('channels')}
            className="flex items-center gap-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 rounded-lg"
          >
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-500 text-zinc-950">
              <Clapperboard className="h-4 w-4" aria-hidden="true" />
            </div>
            <div className="flex items-baseline gap-2.5">
              <span className="text-sm font-semibold tracking-tight text-zinc-50">
                Douyin → Thai Sub
              </span>
              <span className="studio-mono hidden text-[11px] text-zinc-500 sm:inline">
                STUDIO
              </span>
            </div>
          </button>

          <nav aria-label="Điều hướng chính" className="flex flex-wrap items-center gap-1">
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
                  className={`relative inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 sm:text-[13px] ${
                    active
                      ? 'bg-white/[0.09] text-zinc-50'
                      : 'text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100'
                  }`}
                >
                  <Icon
                    className={`h-3.5 w-3.5 shrink-0 ${active ? 'text-amber-400' : 'text-zinc-500'}`}
                    aria-hidden="true"
                  />
                  <span>{label}</span>
                  {active && (
                    <span
                      aria-hidden="true"
                      className="absolute inset-x-3 -bottom-[11px] hidden h-[2px] rounded-full bg-amber-400 md:block"
                    />
                  )}
                </button>
              )
            })}
          </nav>
        </div>
      </header>
      <UpdateBanner />
      {activeTab !== 'settings' && <LegacyNotice onOpen={() => setActiveTab('settings')} />}

      {/* Main Content */}
      <main className="mx-auto w-full max-w-[1440px] px-4 py-6 sm:px-6 lg:px-8">
        {activeTab === 'find' && <FindPage onOpenEditor={handleOpenEditor} />}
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
            onSelectVideo={setSelectedVideoId}
            onBackToFeed={() => setActiveTab('feed')}
          />
        )}

        {activeTab === 'settings' && <SettingsPage />}
      </main>
    </div>
  )
}

export default App
