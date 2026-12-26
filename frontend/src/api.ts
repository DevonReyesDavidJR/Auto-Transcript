export interface BlurBox {
  enabled: boolean
}

/** Where one original caption sits, and when. Found automatically. */
export interface CaptionBox {
  start_sec: number
  end_sec: number
  x_pct: number
  y_pct: number
  w_pct: number
  h_pct: number
  /** The caption's text colour, "#RRGGBB"; empty when it could not be read. */
  color?: string
  role?: string
}

/** Thai gloss for Chinese text seen in the picture. */
export interface ScreenNote {
  start_sec: number
  end_sec: number
  zh_text: string
  th_text: string
  /** caption: the Thai of a Chinese text, drawn in its place; note: an older scan's gloss at the top. */
  kind?: 'note' | 'caption'
  /** note: top edge; caption: the original text's centre. */
  y_pct: number
  x_pct?: number
  /** The original text's width and character height (share of the short side); 0 when unknown. */
  w_pct?: number
  size?: number
  color?: string
  /** What the vision judge says the text is (caption, title, label…); empty when not judged. */
  role?: string
  placement?: 'in_place' | 'above' | 'below'
  h_pct?: number
}

export interface FindFilter {
  topic: string
  keywords: string
  channels: boolean
  douyin: boolean
  orientation: 'prefer_portrait' | 'portrait' | 'any'
  min_likes: number
  max_duration_sec: number
  interval_hours: number
}

export interface FindStatus {
  filter: FindFilter
  scanning: boolean
  message: string
  needs_verification: boolean
  last_run: number
  videos: Video[]
}

export interface AppSettings {
  dtk_url: string
  dtk_key: string
  douyin_provider: string
  douyin_cookie: string
  douyin_api_base_url: string
  douyin_api_key: string
  asr_provider: string
  whisper_model: string
  translation_provider: string
  openai_api_key: string
  gemini_api_key: string
  ollama_base_url: string
  ollama_model: string
  output_resolution: string
  default_blur_box: BlurBox
  /** Times the standard subtitle size (5.6% of the frame's short side). */
  subtitle_scale: number
  /** "auto" = the original caption's colour, else "#RRGGBB". */
  subtitle_color: string
  /** Darkness of the frosted card behind the subtitle, in percent; 0 = no card. */
  subtitle_glass: number
  /** How much the card blurs the picture behind it, in px. */
  subtitle_glass_blur: number
  auto_scan_interval_hours: number
  auto_edit: boolean
  /** Ask a local vision model (Ollama) what each on-screen text is. */
  vision_judge: boolean
  vision_model: string
  output_dir: string
}

export interface VisionJudgeCheck {
  ok: boolean
  message: string
  pull_command: string
}

export type UpdateState = 'idle' | 'downloading' | 'ready' | 'waiting' | 'installing' | 'error'

export interface UpdateStatus {
  current: string
  latest: string | null
  newer: boolean
  notes: string
  can_install: boolean
  state: UpdateState
  progress: number
  message: string
  install_requested: boolean
}

export interface OutputFolder {
  path: string
  default: string
  custom: boolean
}

export interface MachineComponent {
  key: string
  label: string
  detail: string
  size: string
  required: boolean
  installed: boolean
  can_download: boolean
  state: 'idle' | 'downloading' | 'error'
  message: string
}

export interface LegacyLocation {
  key: string
  label: string
  path: string
  size_bytes: number
}

export const RELEASES_URL = 'https://github.com/DevonReyesDavidJR/Auto-Transcript/releases/latest'

export interface Channel {
  id: number
  name: string
  profile_url: string
  min_likes: number
  max_duration_sec: number
  next_cursor: string | null
  last_scanned_at: string | null
}

export type VideoStatus =
  | 'new'
  | 'preparing'
  | 'review_ready'
  | 'rendering'
  | 'exported'
  | 'error'
  | string

export interface Video {
  id: number
  channel_id: number | null
  douyin_id: string
  title: string
  th_title: string
  like_count: number
  duration_sec: number
  cover_url: string
  video_url: string
  width: number
  height: number
  notes: ScreenNote[]
  captions: CaptionBox[] | null
  status: VideoStatus
  raw_path: string | null
  no_vocals_path: string | null
  preview_frame_path: string | null
  output_path: string | null
  blur_box: BlurBox
  /** Off when the soundtrack is only music: the spoken lines are then left out of the export. */
  speech_subtitles: boolean
  subtitle_lang: SubtitleLang
  /** Export frame: '9:16' fills to a Short, 'original' keeps the source's, '' follows the language. */
  aspect: '' | '9:16' | 'original'
  /** Dubbing: the translated lines read aloud over the original sound, lowered under them. */
  dub: boolean
  dub_voice: string
  overflow_segment_ids: number[]
  created_at: string
  updated_at: string
  raw_media_url: string | null
  preview_frame_url: string | null
  output_media_url: string | null
}

export interface Segment {
  index: number
  start_sec: number
  end_sec: number
  zh_text: string
  th_text: string
  estimated_overflow: boolean
  max_recommended_chars: number
}

export interface VideoDetail extends Video {
  segments: Segment[]
  active_job?: JobState | null
}

export interface JobState {
  id: string
  video_id: number
  stage: string
  status: 'queued' | 'running' | 'completed' | 'blocked' | 'failed' | string
  progress: number
  step: string
  error: string | null
  created_at: string
  updated_at: string
}

export interface ScanResult {
  notice?: string | null
  channel_id: number
  found: number
  has_more: boolean
  next_cursor: string | null
  video_ids: number[]
}

export interface ScanAllResult {
  channels_scanned: number
  total_found: number
  results: ScanResult[]
}

export class ApiError extends Error {
  status: number
  detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

export type SubtitleLang = 'th' | 'en' | 'vi'

export const LANG_NAMES: Record<SubtitleLang, string> = { th: 'Thái', en: 'Anh', vi: 'Việt' }

/** The subtitle language as the pages name it: Thai by default, English for Phim, Vietnamese when chosen. */
export function langLabel(video: { subtitle_lang?: SubtitleLang } | null | undefined): string {
  return LANG_NAMES[video?.subtitle_lang ?? 'th']
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  })

  if (!res.ok) {
    let detail = `Lỗi hệ thống (${res.status})`
    try {
      const data = await res.json()
      if (typeof data?.detail === 'string') {
        detail = data.detail
      } else if (Array.isArray(data?.detail)) {
        detail = data.detail
          .map((item: { msg?: string; loc?: string[] }) =>
            item?.msg ? `${item.loc?.join('.') ?? ''}: ${item.msg}` : JSON.stringify(item),
          )
          .join('; ')
      }
    } catch {
      const text = await res.text().catch(() => '')
      if (text) detail = text
    }
    throw new ApiError(res.status, detail)
  }

  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

export interface MusicFilter {
  keywords: string[]
  days: 7 | 30
  min_likes: number
  min_duration_sec: number
  max_duration_sec: number
}

export interface MusicItem {
  douyin_id: string
  name: string
  title: string
  author: string
  cover_url: string
  likes: number
  duration_sec: number
  width: number
  height: number
  create_time: number
  landscape: boolean
  status: 'new' | 'queued' | 'downloading' | 'converting' | 'done' | 'error'
  path: string
  error: string
  /** While downloading: bytes so far, of total_bytes, at speed_bps. */
  downloaded_bytes: number
  total_bytes: number
  speed_bps: number
}

export type FilmFilter = MusicFilter

export interface FilmItem {
  douyin_id: string
  title: string
  author: string
  cover_url: string
  likes: number
  duration_sec: number
  width: number
  height: number
  create_time: number
  landscape: boolean
  added: boolean
}

export interface FilmStatus {
  filter: FilmFilter
  scanning: boolean
  message: string
  needs_verification: boolean
  items: FilmItem[]
}

export interface FilmAddResult {
  added: string[]
  refused: Record<string, string>
}

export interface MusicStatus {
  filter: MusicFilter
  scanning: boolean
  downloading: boolean
  message: string
  needs_verification: boolean
  items: MusicItem[]
  folder: string
}


export const api = {
  // Channels
  listChannels: () => request<Channel[]>('/api/channels'),
  createChannel: (payload: {
    name: string
    profile_url: string
    min_likes: number
    max_duration_sec: number
  }) =>
    request<Channel>('/api/channels', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteChannel: (channelId: number) =>
    request<{ deleted: boolean; id: number }>(`/api/channels/${channelId}`, {
      method: 'DELETE',
    }),
  scanChannel: (channelId: number, loadMore = false, interactive = false) =>
    request<ScanResult>(`/api/channels/${channelId}/scan`, {
      method: 'POST',
      body: JSON.stringify({ load_more: loadMore, interactive }),
    }),
  scanAllChannels: () =>
    request<ScanAllResult>('/api/channels/scan-all', {
      method: 'POST',
    }),

  // Videos
  addVideoFromUrl: (url: string) =>
    request<VideoDetail>('/api/videos/from-url', {
      method: 'POST',
      body: JSON.stringify({ url }),
    }),
  listVideos: (params?: { channel_id?: number; status?: string }) => {
    const qs = new URLSearchParams()
    if (params?.channel_id != null) qs.set('channel_id', String(params.channel_id))
    if (params?.status) qs.set('status', params.status)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<Video[]>(`/api/videos${suffix}`)
  },
  getVideo: (videoId: number) => request<VideoDetail>(`/api/videos/${videoId}`),
  deleteVideo: (videoId: number) =>
    request<{ deleted: boolean; id: number }>(`/api/videos/${videoId}`, { method: 'DELETE' }),
  updateSegments: (videoId: number, segments: Segment[]) =>
    request<{ video_id: number; segments: Segment[] }>(`/api/videos/${videoId}/segments`, {
      method: 'PUT',
      body: JSON.stringify({ segments }),
    }),
  updateTitle: (videoId: number, thTitle: string) =>
    request<{ th_title: string }>(`/api/videos/${videoId}/title`, {
      method: 'PUT',
      body: JSON.stringify({ th_title: thTitle }),
    }),
  updateBlurBox: (videoId: number, blurBox: BlurBox) =>
    request<VideoDetail>(`/api/videos/${videoId}/blur-box`, {
      method: 'PUT',
      body: JSON.stringify(blurBox),
    }),
  getDubVoices: () => request<Record<SubtitleLang, { id: string; name: string }[]>>('/api/dub/voices'),
  updateDub: (videoId: number, enabled: boolean, voice: string) =>
    request<VideoDetail>(`/api/videos/${videoId}/dub`, {
      method: 'PUT',
      body: JSON.stringify({ enabled, voice }),
    }),
  updateAspect: (videoId: number, aspect: '' | '9:16' | 'original') =>
    request<VideoDetail>(`/api/videos/${videoId}/aspect`, {
      method: 'PUT',
      body: JSON.stringify({ aspect }),
    }),
  updateSpeechSubtitles: (videoId: number, enabled: boolean) =>
    request<VideoDetail>(`/api/videos/${videoId}/speech-subtitles`, {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  prepareVideo: (videoId: number, whisperModel?: string) =>
    request<{ job_id: string }>(`/api/videos/${videoId}/prepare`, {
      method: 'POST',
      body: JSON.stringify({ whisper_model: whisperModel }),
    }),
  /** Switch the subtitle language; a job_id when the lines already there are being translated anew. */
  setSubtitleLang: (videoId: number, lang: SubtitleLang) =>
    request<{ job_id: string | null }>(`/api/videos/${videoId}/subtitle-lang`, {
      method: 'PUT',
      body: JSON.stringify({ lang }),
    }),
  retranslateVideo: (videoId: number, translationProvider: string) =>
    request<{ job_id: string }>(`/api/videos/${videoId}/retranslate`, {
      method: 'POST',
      body: JSON.stringify({ translation_provider: translationProvider }),
    }),
  downloadPreview: (videoId: number) =>
    request<VideoDetail>(`/api/videos/${videoId}/download-preview`, {
      method: 'POST',
    }),
  renderVideo: (
    videoId: number,
    payload: {
      output_resolution?: string
    },
  ) =>
    request<{ job_id: string }>(`/api/videos/${videoId}/render`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  saveSrt: (videoId: number) =>
    request<{ path: string }>(`/api/videos/${videoId}/srt`, { method: 'POST' }),

  openOutputFolder: (videoId: number) =>
    request<{ opened: boolean; path: string }>(`/api/videos/${videoId}/open-output-folder`, {
      method: 'POST',
    }),

  scanScreen: (videoId: number) =>
    request<{ job_id: string }>(`/api/videos/${videoId}/screen-scan`, { method: 'POST' }),
  updateNotes: (videoId: number, notes: ScreenNote[]) =>
    request<ScreenNote[]>(`/api/videos/${videoId}/notes`, {
      method: 'PUT',
      body: JSON.stringify({ notes }),
    }),

  // Find videos by topic
  getFind: () => request<FindStatus>('/api/find'),
  saveFind: (filter: FindFilter) =>
    request<FindStatus>('/api/find', { method: 'PUT', body: JSON.stringify(filter) }),
  runFind: (interactive: boolean) =>
    request<{ started: boolean }>('/api/find/run', { method: 'POST', body: JSON.stringify({ interactive }) }),
  translateTopic: (text: string) =>
    request<{ keywords: string }>('/api/find/translate', { method: 'POST', body: JSON.stringify({ text }) }),

  // Nhạc Trung
  getMusic: (showDownloaded: boolean) =>
    request<MusicStatus>(`/api/music?show_downloaded=${showDownloaded}`),
  saveMusic: (filter: MusicFilter) =>
    request<MusicStatus>('/api/music', { method: 'PUT', body: JSON.stringify(filter) }),
  runMusic: (interactive: boolean) =>
    request<{ started: boolean }>('/api/music/run', { method: 'POST', body: JSON.stringify({ interactive }) }),
  downloadMusic: (ids: string[], names: Record<string, string>) =>
    request<{ started: boolean }>('/api/music/download', { method: 'POST', body: JSON.stringify({ ids, names }) }),
  renameMusic: (id: string, name: string) =>
    request<MusicItem>(`/api/music/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  openMusicFolder: () => request<{ path: string }>('/api/music/open-folder', { method: 'POST' }),
  addMusicLink: (url: string) =>
    request<MusicItem>('/api/music/link', { method: 'POST', body: JSON.stringify({ url }) }),
  getFilms: (showAdded: boolean) => request<FilmStatus>(`/api/films?show_added=${showAdded}`),
  saveFilms: (filter: FilmFilter) =>
    request<FilmStatus>('/api/films', { method: 'PUT', body: JSON.stringify(filter) }),
  runFilms: (interactive: boolean) =>
    request<{ started: boolean }>('/api/films/run', { method: 'POST', body: JSON.stringify({ interactive }) }),
  addFilms: (ids: string[]) =>
    request<FilmAddResult>('/api/films/add', { method: 'POST', body: JSON.stringify({ ids }) }),
  addFilmLink: (url: string) =>
    request<FilmAddResult>('/api/films/link', { method: 'POST', body: JSON.stringify({ url }) }),

  // Jobs
  getJob: (jobId: string) => request<JobState>(`/api/jobs/${jobId}`),

  // Settings & Douyin connection test
  getSettings: () => request<AppSettings>('/api/settings'),
  checkVisionJudge: (model: string, baseUrl: string) =>
    request<VisionJudgeCheck>(
      `/api/vision-judge/check?model=${encodeURIComponent(model)}&base_url=${encodeURIComponent(baseUrl)}`,
    ),
  getUpdate: (refresh = false) => request<UpdateStatus>(`/api/update?refresh=${refresh ? 1 : 0}`),
  startUpdate: () => request<UpdateStatus>('/api/update', { method: 'POST' }),
  getOutputFolder: () => request<OutputFolder>('/api/output-folder'),
  listComponents: () => request<MachineComponent[]>('/api/components'),
  downloadComponents: (keys?: string[]) =>
    request<{ queued: string[]; components: MachineComponent[] }>('/api/components/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ keys: keys ?? null }),
    }),
  listLegacy: () => request<LegacyLocation[]>('/api/legacy-locations'),
  removeLegacy: (key: string) =>
    request<void>(`/api/legacy-locations/${encodeURIComponent(key)}`, { method: 'DELETE' }),
  updateSettings: (payload: Partial<AppSettings>) =>
    request<AppSettings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  testDouyinCookie: (payload?: {
    douyin_cookie?: string
    douyin_provider?: string
    douyin_api_base_url?: string
    douyin_api_key?: string
  }) =>
    request<{ ok: boolean }>('/api/douyin/test-cookie', {
      method: 'POST',
      body: JSON.stringify(payload ?? {}),
    }),
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00'
  const total = Math.round(seconds)
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

export function formatTimestamp(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00.0'
  const m = Math.floor(seconds / 60)
  const s = Math.floor(seconds % 60)
  const tenths = Math.floor((seconds - Math.floor(seconds)) * 10)
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}.${tenths}`
}

export function formatLikes(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`
  if (count >= 1_000) return `${(count / 1_000).toFixed(1)}K`
  return String(count)
}

export const STATUS_META: Record<
  string,
  { label: string; badgeClass: string }
> = {
  new: {
    label: 'Mới',
    badgeClass: 'bg-white/[0.06] text-zinc-300 border-white/[0.12]',
  },
  preparing: {
    label: 'Đang nhận dạng & dịch',
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/35',
  },
  review_ready: {
    label: 'Sẵn sàng duyệt',
    badgeClass: 'bg-sky-500/15 text-sky-300 border-sky-500/35',
  },
  rendering: {
    label: 'Đang xuất video',
    badgeClass: 'bg-amber-500/20 text-amber-200 border-amber-400/40',
  },
  exported: {
    label: 'Đã xuất',
    badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35',
  },
  error: {
    label: 'Lỗi',
    badgeClass: 'bg-rose-500/15 text-rose-300 border-rose-500/35',
  },
}
