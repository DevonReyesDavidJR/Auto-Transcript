import { useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Download,
  Film,
  FolderOpen,
  Loader2,
  Pause,
  Play,
  Save,
  ScanText,
  Trash2,
} from 'lucide-react'
import { STATUS_META, api, langLabel, formatDuration, formatTimestamp } from '../api'
import { StageRail } from '../components/StageRail'
import type { BlurBox, JobState, ScreenNote, Segment, Video, VideoDetail } from '../api'
import { BlurBoxPreview } from '../components/BlurBoxPreview'

interface EditorPageProps {
  videoId: number | null
  onSelectVideo: (videoId: number) => void
  onBackToFeed: () => void
}

type JobStage = 'prepare' | 'render' | 'screen'

const JOB_START: Record<JobStage, string> = {
  prepare: 'Đang tải video & nhận dạng phụ đề...',
  render: 'Đang ghép phụ đề & xuất video...',
  screen: 'Đang dò vùng chữ & dịch chữ trên hình...',
}

export function EditorPage({
  videoId,
  onSelectVideo,
  onBackToFeed,
}: EditorPageProps) {
  const [allVideos, setAllVideos] = useState<Video[]>([])
  const [video, setVideo] = useState<VideoDetail | null>(null)
  const lang = langLabel(video)
  const [segments, setSegments] = useState<Segment[]>([])
  const [segmentsDirty, setSegmentsDirty] = useState(false)
  const [notes, setNotes] = useState<ScreenNote[]>([])
  const [notesDirty, setNotesDirty] = useState(false)
  const [outputResolution, setOutputResolution] = useState('1080p')
  const [subtitleLook, setSubtitleLook] = useState({ scale: 1, color: 'auto' })
  const [whisperModel, setWhisperModel] = useState('paraformer-zh')
  const [translator, setTranslator] = useState('local')

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [savingSegments, setSavingSegments] = useState(false)
  const [downloadingPreview, setDownloadingPreview] = useState(false)
  const autoPreviewedIdRef = useRef<number | null>(null)

  const [activeJob, setActiveJob] = useState<JobState | null>(null)
  const pollTimerRef = useRef<number | null>(null)

  // Preview mode: original+blur vs exported output
  const [previewMode, setPreviewMode] = useState<'original' | 'exported'>('original')

  // Segment playback state
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const [activeSegmentIdx, setActiveSegmentIdx] = useState<number | null>(null)
  const [dubVoices, setDubVoices] = useState<Record<'th' | 'en', { id: string; name: string }[]> | null>(null)
  const [playingSegmentIdx, setPlayingSegmentIdx] = useState<number | null>(null)
  const stopAtSecRef = useRef<number | null>(null)

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [])

  useEffect(() => stopPolling, [stopPolling])

  const loadVideoDetail = useCallback(async (id: number) => {
    const detail = await api.getVideo(id)
    setVideo(detail)
    setSegments(detail.segments)
    setSegmentsDirty(false)
    setNotes(detail.notes)
    setNotesDirty(false)
    setActiveSegmentIdx(detail.segments[0]?.index ?? null)
    return detail
  }, [])

  const handleDownloadPreview = useCallback(async (id: number) => {
    setDownloadingPreview(true)
    setError(null)
    try {
      const detail = await api.downloadPreview(id)
      setVideo(detail)
      setNotice('Đã tải khung hình thật từ video (đúng tỉ lệ).')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể tải video xem trước.')
    } finally {
      setDownloadingPreview(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    async function init() {
      setLoading(true)
      setError(null)
      setNotice(null)
      stopPolling()
      setActiveJob(null)
      try {
        const [vids, cfg] = await Promise.all([api.listVideos(), api.getSettings()])
        if (cancelled) return
        setAllVideos(vids)
        setOutputResolution(cfg.output_resolution || '1080p')
        setSubtitleLook({ scale: cfg.subtitle_scale ?? 1, color: cfg.subtitle_color || 'auto' })
        setWhisperModel(cfg.whisper_model || 'paraformer-zh')
        setTranslator(cfg.translation_provider || 'local')

        const targetId = videoId ?? vids[0]?.id ?? null
        if (targetId != null) {
          if (videoId == null) onSelectVideo(targetId)
          const detail = await loadVideoDetail(targetId)
          if (cancelled) return
          setPreviewMode(detail.output_media_url && detail.status === 'exported' ? 'exported' : 'original')
          // Resume live progress bar if a background job is already running (e.g. after Cmd+R or tab switch)
          if (detail.active_job && (detail.active_job.status === 'queued' || detail.active_job.status === 'running')) {
            setActiveJob(detail.active_job)
            startJobPolling(
              detail.active_job.id,
              detail.id,
              detail.active_job.stage in JOB_START ? (detail.active_job.stage as JobStage) : 'prepare',
            )
          }
          // Cover thumbnails can have a different aspect ratio than the real video, so fetch the real one.
          if (
            !detail.raw_media_url &&
            !detail.preview_frame_url &&
            detail.status !== 'preparing' &&
            detail.status !== 'rendering' &&
            autoPreviewedIdRef.current !== detail.id
          ) {
            autoPreviewedIdRef.current = detail.id
            void handleDownloadPreview(detail.id)
          }
        } else {
          setVideo(null)
          setSegments([])
          setNotes([])
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Không thể tải dữ liệu biên tập.')
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void init()
    return () => {
      cancelled = true
    }
  }, [videoId, loadVideoDetail, onSelectVideo, stopPolling, handleDownloadPreview])

  // Auto-pause video when segment playback reaches end_sec
  useEffect(() => {
    const vid = videoRef.current
    if (!vid) return

    const onTimeUpdate = () => {
      const stopAt = stopAtSecRef.current
      if (stopAt != null && vid.currentTime >= stopAt) {
        vid.pause()
        stopAtSecRef.current = null
        setPlayingSegmentIdx(null)
      }
    }
    const onPause = () => {
      setPlayingSegmentIdx(null)
    }

    vid.addEventListener('timeupdate', onTimeUpdate)
    vid.addEventListener('pause', onPause)
    return () => {
      vid.removeEventListener('timeupdate', onTimeUpdate)
      vid.removeEventListener('pause', onPause)
    }
  }, [video?.raw_media_url, previewMode])

  function handlePlaySegment(seg: Segment) {
    setActiveSegmentIdx(seg.index)
    if (previewMode !== 'original') {
      setPreviewMode('original')
      return
    }
    const vid = videoRef.current
    if (!vid) return

    if (playingSegmentIdx === seg.index && !vid.paused) {
      vid.pause()
      stopAtSecRef.current = null
      setPlayingSegmentIdx(null)
      return
    }

    stopAtSecRef.current = seg.end_sec
    vid.currentTime = Math.max(0, seg.start_sec)
    setPlayingSegmentIdx(seg.index)
    vid.play().catch(() => {
      setPlayingSegmentIdx(null)
      stopAtSecRef.current = null
    })
  }

  function handleSegmentTextChange(index: number, nextThText: string) {
    setActiveSegmentIdx(index)
    setSegments((prev) =>
      prev.map((s) => (s.index === index ? { ...s, th_text: nextThText } : s)),
    )
    setSegmentsDirty(true)
  }

  async function handleSaveSegments(): Promise<boolean> {
    if (!video) return false
    setSavingSegments(true)
    setError(null)
    setNotice(null)
    try {
      const res = await api.updateSegments(video.id, segments)
      setSegments(res.segments)
      setSegmentsDirty(false)
      setNotice(`Đã lưu phụ đề tiếng ${lang}.`)
      return true
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu phụ đề.')
      return false
    } finally {
      setSavingSegments(false)
    }
  }

  async function handleTitleSave(next: string) {
    if (!video || next.trim() === video.th_title) return
    setError(null)
    try {
      const { th_title } = await api.updateTitle(video.id, next)
      const rename = <T extends Video>(v: T): T => (v.id === video.id ? { ...v, th_title } : v)
      setVideo((prev) => (prev ? rename(prev) : prev))
      setAllVideos((prev) => prev.map(rename))
      setNotice(`Đã lưu tên tiếng ${lang}.`)
    } catch (err) {
      setError(err instanceof Error ? err.message : `Không thể lưu tên tiếng ${lang}.`)
    }
  }

  async function handleBlurToggle(next: BlurBox) {
    if (!video) return
    setError(null)
    try {
      setVideo(await api.updateBlurBox(video.id, next))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu lựa chọn làm mờ.')
    }
  }

  useEffect(() => {
    api.getDubVoices().then(setDubVoices).catch(() => setDubVoices(null))
  }, [])

  async function handleDub(enabled: boolean, voice: string) {
    if (!video) return
    setError(null)
    try {
      setVideo(await api.updateDub(video.id, enabled, voice))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu lựa chọn lồng tiếng.')
    }
  }

  async function handleAspect(aspect: '9:16' | 'original') {
    if (!video) return
    setError(null)
    try {
      setVideo(await api.updateAspect(video.id, aspect))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu khung hình xuất.')
    }
  }

  async function handleSpeechToggle(enabled: boolean) {
    if (!video) return
    setError(null)
    try {
      setVideo(await api.updateSpeechSubtitles(video.id, enabled))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu lựa chọn phụ đề lời nói.')
    }
  }

  function changeNotes(next: ScreenNote[]) {
    setNotes(next)
    setNotesDirty(true)
  }

  async function handleSaveNotes(): Promise<boolean> {
    if (!video) return false
    setError(null)
    try {
      setNotes(await api.updateNotes(video.id, notes))
      setNotesDirty(false)
      setNotice('Đã lưu chú thích trên hình.')
      return true
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu chú thích.')
      return false
    }
  }

  async function handleScanScreen() {
    if (!video) return
    if (
      notes.length > 0 &&
      !window.confirm(`Quét lại sẽ thay ${notes.length} chú thích hiện tại, kể cả các câu bạn đã sửa. Tiếp tục?`)
    ) return
    setError(null)
    setNotice(null)
    // The job reloads the video when it ends, so unsaved subtitle edits must be stored first.
    if (segmentsDirty && !(await handleSaveSegments())) return
    try {
      const { job_id } = await api.scanScreen(video.id)
      startJobPolling(job_id, video.id, 'screen')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể quét chữ trên hình.')
    }
  }

  function startJobPolling(jobId: string, targetVideoId: number, stage: JobStage) {
    stopPolling()
    setActiveJob({
      id: jobId,
      video_id: targetVideoId,
      stage,
      status: 'running',
      progress: 5,
      step: JOB_START[stage],
      error: null,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    })

    pollTimerRef.current = window.setInterval(async () => {
      try {
        const job = await api.getJob(jobId)
        setActiveJob(job)
        if (job.status === 'completed' || job.status === 'failed' || job.status === 'blocked') {
          stopPolling()
          const refreshed = await loadVideoDetail(targetVideoId)
          if (job.status === 'completed') {
            if (stage === 'render') {
              setNotice(`Xuất video sub ${lang} thành công! Bạn có thể xem trước hoặc mở thư mục chứa file.`)
              if (refreshed.output_media_url) setPreviewMode('exported')
            } else if (stage === 'screen') {
              setNotice(`Đã dò xong chữ trên hình: ${refreshed.notes.length} chú thích.`)
            } else {
              setNotice(`${job.step}. Hãy duyệt lại trước khi xuất.`)
            }
          } else if (job.status === 'failed') {
            setError(job.error || 'Tác vụ thất bại.')
          }
        }
      } catch {
        stopPolling()
      }
    }, 500)
  }

  async function handlePrepare() {
    if (!video) return
    if (
      segments.length > 0 &&
      !window.confirm(
        `Nhận dạng lại bằng ${whisperModel} sẽ thay toàn bộ ${segments.length} câu thoại và ${notes.length} chú thích hiện tại, kể cả phần bạn đã sửa. Tiếp tục?`,
      )
    ) return
    setError(null)
    setNotice(null)
    try {
      const { job_id } = await api.prepareVideo(video.id, whisperModel)
      startJobPolling(job_id, video.id, 'prepare')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể bắt đầu tải & dịch video.')
    }
  }

  async function handleRetranslate() {
    if (!video) return
    if (
      !window.confirm(
        `Tạo lại sẽ thay toàn bộ ${segments.length} câu phụ đề ${lang}, kể cả các câu bạn đã sửa. Tiếp tục?`,
      )
    ) return
    setError(null)
    setNotice(null)
    try {
      if (notesDirty && !(await handleSaveNotes())) return
      const { job_id } = await api.retranslateVideo(video.id, translator)
      startJobPolling(job_id, video.id, 'prepare')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể tạo lại phụ đề.')
    }
  }

  async function handleRender() {
    if (!video) return
    setError(null)
    setNotice(null)
    if (segmentsDirty) {
      const ok = await handleSaveSegments()
      if (!ok) return
    }
    if (notesDirty && !(await handleSaveNotes())) return
    try {
      const { job_id } = await api.renderVideo(video.id, {
        output_resolution: outputResolution,
      })
      startJobPolling(job_id, video.id, 'render')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể bắt đầu xuất video.')
    }
  }

  async function handleOpenOutputFolder() {
    if (!video) return
    try {
      const res = await api.openOutputFolder(video.id)
      setNotice(`Đã mở Finder tại: ${res.path}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể mở thư mục xuất.')
    }
  }

  const activeSegment =
    segments.find((s) => s.index === activeSegmentIdx) ?? segments[0] ?? null
  const isJobRunning = activeJob?.status === 'running' || activeJob?.status === 'queued'
  const statusMeta = video
    ? STATUS_META[video.status] ?? {
        label: video.status,
        badgeClass: 'bg-slate-800 text-slate-200 border-slate-700',
      }
    : null

  if (loading) {
    return (
      <div className="flex items-center justify-center gap-2 py-20 text-sm text-slate-400">
        <Loader2 className="h-5 w-5 animate-spin" />
        <span>Đang tải trình biên tập...</span>
      </div>
    )
  }

  if (!video) {
    return (
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 px-6 py-16 text-center">
        <Film className="mx-auto h-10 w-10 text-slate-600" />
        <p className="mt-3 text-sm font-medium text-slate-200">Chưa có video nào để biên tập</p>
        <p className="mt-1 text-xs text-slate-400">
          Quét kênh Douyin hoặc dán link video lẻ trước, sau đó quay lại đây.
        </p>
        <button
          type="button"
          onClick={onBackToFeed}
          className="mt-4 inline-flex items-center gap-2 rounded-xl bg-amber-400 px-4 py-2 text-sm font-medium text-zinc-950 transition hover:bg-amber-300"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>Về Kho Video</span>
        </button>
      </div>
    )
  }

  return (
    <div className="space-y-5">
      {/* Studio Top Bar */}
      <div className="flex flex-col gap-3 rounded-xl border border-white/[0.08] bg-panel px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            onClick={onBackToFeed}
            aria-label="Quay lại Kho Video"
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.1] bg-white/[0.04] text-zinc-300 transition-colors hover:border-white/20 hover:bg-white/[0.08] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400"
          >
            <ArrowLeft className="h-4 w-4" />
          </button>

          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-[15px] font-semibold tracking-tight text-zinc-50 sm:text-base">
                {video.title || `Douyin #${video.douyin_id}`}
              </h1>
              {statusMeta && (
                <span
                  className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${statusMeta.badgeClass}`}
                >
                  {statusMeta.label}
                </span>
              )}
            </div>
            <p className="studio-mono mt-0.5 text-[11px] text-zinc-500">
              ID {video.douyin_id} · {formatDuration(video.duration_sec)} · {segments.length} câu thoại
            </p>
          </div>
          <div className="hidden w-56 shrink-0 md:block">
            <StageRail video={video} />
          </div>
        </div>

        {/* Quick Video Switcher */}
        {allVideos.length > 1 && (
          <select
            aria-label="Chuyển video đang biên tập"
            value={String(video.id)}
            onChange={(e) => onSelectVideo(Number(e.target.value))}
            className="max-w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-1.5 text-xs text-zinc-200 focus-visible:border-amber-400 focus-visible:outline-none sm:max-w-[240px]"
          >
            {allVideos.map((v) => (
              <option key={v.id} value={String(v.id)}>
                {(v.th_title || v.title || v.douyin_id).slice(0, 42)} ({STATUS_META[v.status]?.label ?? v.status})
              </option>
            ))}
          </select>
        )}
      </div>

      <label className="block rounded-xl border border-white/[0.08] bg-panel px-4 py-3 text-xs text-zinc-400">
        Tên tiếng {lang} (tự đặt khi dịch, dùng làm tên file xuất, tối đa 100 ký tự)
        <input
          key={`${video.id}-${video.th_title}`}
          type="text"
          lang="th"
          maxLength={100}
          defaultValue={video.th_title}
          placeholder="Để trống, app sẽ tự đặt khi dịch hoặc xuất"
          onBlur={(e) => void handleTitleSave(e.target.value)}
          className="mt-1.5 w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
        />
      </label>

      {/* Banners & Job Progress */}
      {activeJob && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/[0.07] px-4 py-3.5">
          <div className="flex items-center justify-between text-xs font-medium text-amber-200">
            <span className="inline-flex items-center gap-2">
              {isJobRunning && <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none text-amber-400" />}
              <span>{activeJob.step || 'Đang xử lý...'}</span>
            </span>
            <span className="studio-mono text-amber-300">{activeJob.progress}%</span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
            <div
              className={`h-full rounded-full transition-[width] duration-300 motion-reduce:transition-none ${
                activeJob.status === 'failed'
                  ? 'bg-rose-500'
                  : activeJob.status === 'completed'
                    ? 'bg-emerald-500'
                    : 'bg-amber-400'
              }`}
              style={{ width: `${Math.max(5, activeJob.progress)}%` }}
            />
          </div>
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {notice && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3.5 text-sm text-emerald-200">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
          <span>{notice}</span>
        </div>
      )}

      {/* Main 2-Column Workspace */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(320px,400px)_1fr] xl:grid-cols-[minmax(360px,440px)_1fr]">
        {/* Left: Adaptive Blur Box & Output Video Player */}
        <div className="space-y-4">
          {video.output_media_url && (
            <div className="grid grid-cols-2 gap-1.5 rounded-xl border border-slate-800 bg-slate-900 p-1">
              <button
                type="button"
                onClick={() => setPreviewMode('original')}
                className={`rounded-lg py-1.5 text-xs font-semibold transition ${
                  previewMode === 'original'
                    ? 'bg-indigo-600 text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Bản gốc &amp; Xem trước
              </button>
              <button
                type="button"
                onClick={() => setPreviewMode('exported')}
                className={`rounded-lg py-1.5 text-xs font-semibold transition ${
                  previewMode === 'exported'
                    ? 'bg-emerald-600 text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Video đã xuất
              </button>
            </div>
          )}

          {previewMode === 'exported' && video.output_media_url ? (
            <div className="flex flex-col items-center gap-3">
              <div className="w-full overflow-hidden rounded-2xl border border-emerald-500/40 bg-black shadow-2xl">
                <video
                  key={video.updated_at}
                  src={`${video.output_media_url}?v=${encodeURIComponent(video.updated_at)}`}
                  controls
                  playsInline
                  className="mx-auto max-h-[600px] w-full object-contain"
                />
              </div>
              <button
                type="button"
                onClick={handleOpenOutputFolder}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-amber-400 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-amber-300"
              >
                <FolderOpen className="h-4 w-4" />
                <span>Mở thư mục xuất</span>
              </button>
            </div>
          ) : (
            <BlurBoxPreview
              videoRef={videoRef}
              rawMediaUrl={video.raw_media_url}
              previewFrameUrl={video.preview_frame_url}
              coverUrl={video.cover_url}
              blurBox={video.blur_box}
              captions={video.captions}
              notes={notes}
              subtitleText={activeSegment?.th_text ?? ''}
              subtitleScale={subtitleLook.scale}
              subtitleColor={subtitleLook.color}
              downloadingPreview={downloadingPreview}
              onDownloadPreview={() => void handleDownloadPreview(video.id)}
              onChange={(next) => void handleBlurToggle(next)}
              speechSubtitles={video.speech_subtitles}
              onSpeechSubtitlesChange={(enabled) => void handleSpeechToggle(enabled)}
              lang={lang}
            />
          )}
        </div>

        {/* Right: Render Controls + Editable Segment Table */}
        <div className="min-w-0 space-y-4">
          {/* Render Controls Card */}
          <div className="rounded-xl border border-white/[0.08] bg-panel p-4">
            <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
              <div className="md:col-span-2">
                <span className="mb-1.5 block text-xs font-medium text-zinc-300">Khung hình xuất</span>
                <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Khung hình xuất">
                  {([
                    ['original', 'Giữ khung gốc', 'Phim ngang giữ 16:9, không nền mờ'],
                    ['9:16', 'Dọc 9:16 (Shorts)', 'Đặt hình vào giữa, nền mờ trên dưới'],
                  ] as const).map(([value, title, hint]) => {
                    const current = video.aspect || (video.subtitle_lang === 'th' ? '9:16' : 'original')
                    const on = current === value
                    return (
                      <button
                        key={value}
                        type="button"
                        role="radio"
                        aria-checked={on}
                        onClick={() => void handleAspect(value)}
                        className={`rounded-lg border px-3 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 ${
                          on
                            ? 'border-amber-400 bg-amber-400/10 text-zinc-100'
                            : 'border-white/[0.1] bg-canvas text-zinc-300 hover:border-white/[0.2]'
                        }`}
                      >
                        <span className="block text-sm font-medium">{title}</span>
                        <span className="block text-[11px] text-zinc-500">{hint}</span>
                      </button>
                    )
                  })}
                </div>
              </div>
              <div className="md:col-span-2">
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex cursor-pointer items-center gap-2 text-xs font-medium text-zinc-300">
                    <input
                      type="checkbox"
                      checked={video.dub}
                      onChange={(e) => void handleDub(e.target.checked, video.dub_voice)}
                      className="h-4 w-4 accent-amber-400"
                    />
                    Lồng tiếng {lang} khi xuất video
                  </label>
                  {video.dub && dubVoices && (
                    <select
                      aria-label="Giọng lồng tiếng"
                      value={video.dub_voice || dubVoices[video.subtitle_lang][0]?.id}
                      onChange={(e) => void handleDub(true, e.target.value)}
                      className="ml-auto rounded-lg border border-white/[0.1] bg-canvas px-2.5 py-1.5 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
                    >
                      {dubVoices[video.subtitle_lang].map((v) => (
                        <option key={v.id} value={v.id}>{v.name}</option>
                      ))}
                    </select>
                  )}
                </div>
                <p className="mt-1 text-[11px] text-zinc-500">
                  {video.dub
                    ? 'Mỗi câu phụ đề được đọc bằng giọng Microsoft Edge (cần mạng). Tiếng Trung gốc được hạ nhỏ khi có lời lồng.'
                    : 'Tắt: giữ nguyên âm thanh gốc, chỉ gắn phụ đề.'}
                </p>
              </div>
              <div className="md:col-span-2">
                <label htmlFor="editor-whisper" className="mb-1.5 block text-xs font-medium text-zinc-300">
                  Model nhận dạng lời thoại tiếng Trung (ASR)
                </label>
                <div className="flex gap-2">
                  <select
                    id="editor-whisper"
                    value={whisperModel}
                    onChange={(e) => setWhisperModel(e.target.value)}
                    className="min-w-0 flex-1 rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
                  >
                    <option value="paraformer-zh">FunASR Paraformer-zh — Chuẩn tiếng Trung nhất (Alibaba, khuyên dùng)</option>
                    <option value="sensevoice-onnx">SenseVoice ONNX (sherpa-onnx) — Siêu nhẹ &amp; nhanh cho Windows</option>
                    <option value="large-v3">Whisper large-v3 — Hợp nhiều phương ngữ / nhạc nền lớn</option>
                    <option value="large-v3-turbo">Whisper large-v3-turbo — Nhanh &amp; chuẩn</option>
                    <option value="medium">Whisper medium — Cân bằng</option>
                    <option value="small">Whisper small — Nhẹ</option>
                    <option value="base">Whisper base — Rất nhẹ</option>
                  </select>
                  {video.raw_media_url && (
                    <button
                      type="button"
                      onClick={() => void handlePrepare()}
                      disabled={isJobRunning}
                      className="shrink-0 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3 py-2 text-xs font-medium text-zinc-100 transition-colors hover:bg-white/[0.1] disabled:opacity-45"
                    >
                      {segments.length > 0 ? 'Nhận dạng & dịch lại' : 'Nhận dạng & dịch'}
                    </button>
                  )}
                </div>
                <p className="mt-1 text-[11px] text-zinc-500">
                  Nhận dạng trực tiếp từ âm thanh gốc (không tách vocal). Lựa chọn này thành mặc định cho video sau.
                </p>
              </div>

              {segments.length > 0 && (
                <div className="md:col-span-2">
                  <label htmlFor="editor-translator" className="mb-1.5 block text-xs font-medium text-zinc-300">
                    Bộ dịch phụ đề Trung – {lang}
                  </label>
                  <div className="flex gap-2">
                    <select
                      id="editor-translator"
                      value={translator}
                      onChange={(e) => setTranslator(e.target.value)}
                      className="min-w-0 flex-1 rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
                    >
                      <option value="local">Hy-MT3 1.8B · MLX (chạy trên Mac, miễn phí)</option>
                      <option value="ollama">Ollama GGUF · Qwen2.5 / Hunyuan-MT (Offline Windows &amp; Mac)</option>
                      <option value="gemini">Google Gemini (cần API key)</option>
                      <option value="openai">OpenAI (cần API key, trả phí)</option>
                      <option value="google_free">Google Translate (miễn phí)</option>
                    </select>
                    <button
                      type="button"
                      onClick={() => void handleRetranslate()}
                      disabled={isJobRunning}
                      className="shrink-0 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3 py-2 text-xs font-medium text-zinc-100 transition-colors hover:bg-white/[0.1] disabled:opacity-45"
                    >
                      Dịch lại phụ đề
                    </button>
                  </div>
                  <p className="mt-1 text-[11px] text-zinc-500">
                    Dịch lại trực tiếp từ lời thoại tiếng Trung bên dưới, giữ trọn ý nghĩa (không cắt ngắn).
                  </p>
                </div>
              )}

              <div className="md:col-span-2">
                <label
                  htmlFor="editor-resolution"
                  className="mb-1.5 block text-xs font-medium text-zinc-300"
                >
                  Độ phân giải xuất video ({video.dub ? `Lồng tiếng ${lang}` : "Giữ nguyên âm thanh gốc"} · Sub {lang})
                </label>
                <select
                  id="editor-resolution"
                  value={outputResolution}
                  onChange={(e) => setOutputResolution(e.target.value)}
                  className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
                >
                  <option value="1080p">FHD 1080p — Nét, nhanh (Khuyên dùng)</option>
                  <option value="2160p">4K 2160p — Siêu nét, ưu tiên codec YouTube</option>
                  <option value="original">Giữ nguyên độ phân giải gốc Douyin</option>
                </select>
              </div>
            </div>

            <div className="mt-4 flex flex-wrap items-center justify-between gap-2.5 border-t border-white/[0.08] pt-4">
              <div className="flex flex-wrap items-center gap-2">
                {!video.raw_media_url && (
                  <button
                    type="button"
                    onClick={handlePrepare}
                    disabled={isJobRunning}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-amber-400 px-3.5 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:opacity-45"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>Tải &amp; Dịch video này</span>
                  </button>
                )}

                {!video.raw_media_url && (
                  <button
                    type="button"
                    onClick={() => void handleDownloadPreview(video.id)}
                    disabled={downloadingPreview || isJobRunning}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-zinc-100 transition-colors hover:bg-white/[0.1] disabled:opacity-45"
                  >
                    {downloadingPreview ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                    ) : (
                      <Film className="h-3.5 w-3.5" />
                    )}
                    <span>Xem trước video</span>
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => void handleSaveSegments()}
                  disabled={savingSegments || !segmentsDirty || segments.length === 0}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-zinc-100 transition-colors hover:bg-white/[0.1] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {savingSegments ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                  ) : (
                    <Save className="h-3.5 w-3.5" />
                  )}
                  <span>{segmentsDirty ? 'Lưu phụ đề *' : 'Đã lưu phụ đề'}</span>
                </button>

                {video.output_media_url && (
                  <button
                    type="button"
                    onClick={handleOpenOutputFolder}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/35 bg-emerald-500/15 px-3.5 py-2 text-xs font-medium text-emerald-300 transition-colors hover:bg-emerald-500/25"
                  >
                    <FolderOpen className="h-3.5 w-3.5" />
                    <span>Mở thư mục xuất</span>
                  </button>
                )}
              </div>

              <button
                type="button"
                onClick={() => void handleRender()}
                disabled={isJobRunning || !video.raw_media_url || segments.length === 0}
                className="inline-flex items-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:cursor-not-allowed disabled:opacity-40 sm:text-sm"
              >
                {isJobRunning ? (
                  <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" />
                ) : (
                  <Film className="h-4 w-4" />
                )}
                <span>Xuất video (Sub {lang})</span>
              </button>
            </div>
          </div>

          {/* Thai notes for signs and b-roll text */}
          <section className="rounded-xl border border-white/[0.08] bg-panel">
            <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
              <div>
                <h2 className="text-sm font-semibold text-zinc-100">Chú thích chữ trên hình ({notes.length})</h2>
                <p className="text-xs text-zinc-500">
                  Chỉ lấy chữ to, giữ lâu hoặc được nhắc trong lời thoại. Để trống câu {lang} thì không hiện.
                </p>
              </div>
              <div className="flex gap-2">
                {notesDirty && (
                  <button
                    type="button"
                    onClick={() => void handleSaveNotes()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3 py-1.5 text-xs font-medium text-zinc-100 hover:bg-white/[0.1]"
                  >
                    <Save className="h-3.5 w-3.5" />
                    Lưu chú thích
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => void handleScanScreen()}
                  disabled={isJobRunning || !video.raw_media_url}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-3 py-1.5 text-xs font-medium text-zinc-100 hover:bg-white/[0.1] disabled:opacity-45"
                >
                  <ScanText className="h-3.5 w-3.5" />
                  {video.captions === null ? 'Quét chữ trên hình' : 'Quét lại chữ trên hình'}
                </button>
              </div>
            </div>
            {notes.length > 0 && (
              <ul className="divide-y divide-white/[0.06] border-t border-white/[0.08]">
                {notes.map((note, i) => (
                  <li key={`${note.start_sec}-${note.zh_text}`} className="grid items-center gap-3 px-4 py-2.5 md:grid-cols-[110px_1fr_1.35fr_auto]">
                    <span className="studio-mono text-[11px] text-zinc-500">
                      {formatTimestamp(note.start_sec)} – {formatTimestamp(note.end_sec)}
                    </span>
                    <span lang="zh" className="break-words text-sm text-zinc-300">{note.zh_text}</span>
                    <input
                      lang="th"
                      value={note.th_text}
                      onChange={(e) => changeNotes(notes.map((n, j) => (j === i ? { ...n, th_text: e.target.value } : n)))}
                      aria-label={`Chú thích tiếng ${lang} cho ${note.zh_text}`}
                      className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-50 focus-visible:border-amber-400 focus-visible:outline-none"
                    />
                    <button
                      type="button"
                      onClick={() => changeNotes(notes.filter((_, j) => j !== i))}
                      aria-label={`Xoá chú thích ${note.zh_text}`}
                      className="rounded-md p-2 text-zinc-500 hover:bg-white/[0.06] hover:text-rose-300"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* Subtitle Timecode Cue Sheet */}
          <div className="overflow-hidden rounded-xl border border-white/[0.08] bg-panel">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] px-4 py-3">
              <h2 className="text-sm font-semibold text-zinc-100">
                Bảng thoại &amp; Phụ đề tiếng {lang} ({segments.length})
              </h2>
              <span className="text-xs text-zinc-500">
                Sửa phụ đề tiếng {lang} trực tiếp · Bấm Play để nghe lại đoạn gốc
              </span>
            </div>

            {segments.length === 0 ? (
              <div className="px-5 py-12 text-center text-sm text-zinc-500">
                Chưa có phụ đề. Hãy nhấn &ldquo;Tải &amp; Dịch video này&rdquo; để nhận diện lời thoại tiếng Trung và dịch sang tiếng {lang}.
              </div>
            ) : (
              <div className="max-h-[620px] divide-y divide-white/[0.06] overflow-y-auto">
                {segments.map((seg) => {
                  const isPlayingThis = playingSegmentIdx === seg.index
                  const isSelected = activeSegmentIdx === seg.index

                  return (
                    <div
                      key={seg.index}
                      className={`grid grid-cols-1 gap-3 border-l-2 p-3.5 transition-colors md:grid-cols-[104px_1fr_1.6fr] ${
                        isSelected
                          ? 'border-l-amber-400 bg-white/[0.04]'
                          : 'border-l-transparent hover:bg-white/[0.02]'
                      }`}
                    >
                      {/* Time + Play Original Segment */}
                      <div className="flex items-center justify-between gap-2 md:flex-col md:items-start md:justify-start">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              handlePlaySegment(seg)
                            }}
                            disabled={!video.raw_media_url}
                            title="Phát đoạn video gốc"
                            aria-label={`Phát câu ${seg.index + 1}`}
                            className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md transition-colors disabled:opacity-40 ${
                              isPlayingThis
                                ? 'bg-amber-500 text-zinc-950'
                                : 'border border-white/[0.12] bg-white/[0.04] text-zinc-200 hover:border-amber-400/60 hover:text-white'
                            }`}
                          >
                            {isPlayingThis ? (
                              <Pause className="h-3 w-3" />
                            ) : (
                              <Play className="h-3 w-3" />
                            )}
                          </button>
                          <span className="studio-mono text-xs font-medium text-zinc-400">
                            #{String(seg.index + 1).padStart(2, '0')}
                          </span>
                        </div>

                        <div className={`studio-mono text-[11px] ${isSelected ? 'text-amber-300' : 'text-zinc-500'}`}>
                          {formatTimestamp(seg.start_sec)} – {formatTimestamp(seg.end_sec)}
                        </div>
                      </div>

                      {/* Chinese Source */}
                      <div className="min-w-0">
                        <p className="mb-1 text-xs font-medium text-zinc-500 md:hidden">
                          Tiếng Trung
                        </p>
                        <p className="text-sm leading-relaxed text-zinc-300 break-words">
                          {seg.zh_text || <span className="italic text-zinc-600">(Trống)</span>}
                        </p>
                      </div>

                      {/* Editable Thai */}
                      <div className="min-w-0 space-y-1.5">
                        <div className="flex flex-wrap items-center justify-between gap-1.5 md:hidden">
                          <span className="text-xs font-medium text-zinc-500">
                            Tiếng {lang}
                          </span>
                        </div>

                        <textarea
                          rows={2}
                          value={seg.th_text}
                          onChange={(e) => handleSegmentTextChange(seg.index, e.target.value)}
                          onFocus={() => setActiveSegmentIdx(seg.index)}
                          aria-label={`Phụ đề tiếng ${lang} câu ${seg.index + 1}`}
                          className="w-full resize-y rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm leading-relaxed text-zinc-50 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400/40"
                        />
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
