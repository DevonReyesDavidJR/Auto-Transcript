import { useEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import {
  Download,
  Eye,
  EyeOff,
  Loader2,
  Maximize2,
  Pause,
  Play,
  Square,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import { formatTimestamp } from '../api'
import type { BlurBox, CaptionBox, ScreenNote } from '../api'
import { clauseLines, resolveSubtitleColor, subtitleTextStyle } from './SubtitleStyle'

interface BlurBoxPreviewProps {
  videoRef: RefObject<HTMLVideoElement | null>
  rawMediaUrl: string | null
  previewFrameUrl: string | null
  coverUrl: string
  blurBox: BlurBox
  captions: CaptionBox[] | null
  notes: ScreenNote[]
  subtitleText: string
  /** Settings: times the standard size, and "auto" or "#RRGGBB". */
  subtitleScale?: number
  subtitleColor?: string
  downloadingPreview?: boolean
  onDownloadPreview?: () => void
  onChange: (next: BlurBox) => void
  /** Whether the spoken lines go in the video; off for a soundtrack that is only music. */
  speechSubtitles?: boolean
  onSpeechSubtitlesChange?: (enabled: boolean) => void
}

interface ControlsProps {
  playing: boolean
  time: number
  duration: number
  muted: boolean
  onToggle: () => void
  onSeek: (t: number) => void
  onMute: () => void
  className: string
}

const ROLE_LABELS: Record<string, string> = {
  caption: 'Phụ đề',
  title: 'Tiêu đề',
  label: 'Nhãn',
  watermark: 'Watermark',
}

function ratioLabel(w: number, h: number): string {
  const r = w / h
  if (Math.abs(r - 16 / 9) < 0.03) return '16:9'
  if (Math.abs(r - 9 / 16) < 0.03) return '9:16'
  if (Math.abs(r - 1) < 0.03) return '1:1'
  return `${w}×${h}`
}

function Controls({ playing, time, duration, muted, onToggle, onSeek, onMute, className }: ControlsProps) {
  return (
    <div className={className}>
      <button
        type="button"
        onClick={onToggle}
        aria-label={playing ? 'Tạm dừng video' : 'Phát video'}
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-500 text-zinc-950 transition-colors hover:bg-amber-400"
      >
        {playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
      </button>

      <input
        type="range"
        min={0}
        max={duration || 1}
        step={0.1}
        value={Math.min(time, duration || 1)}
        onChange={(e) => onSeek(Number(e.target.value))}
        aria-label="Thanh thời gian video"
        className="h-1.5 flex-1 accent-indigo-500"
      />

      <span className="shrink-0 text-[11px] text-slate-400 tabular-nums">{formatTimestamp(time)}</span>

      <button
        type="button"
        onClick={onMute}
        aria-label={muted ? 'Bật tiếng' : 'Tắt tiếng'}
        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-slate-400 transition hover:bg-slate-800 hover:text-slate-100"
      >
        {muted ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
      </button>
    </div>
  )
}

// Matches the soft edge of the exported video: the blur reaches 10px past the caption and fades over 20px.
const FADE = 'transparent, #000 20px, #000 calc(100% - 20px), transparent'
const SOFT_EDGE = {
  padding: 10,
  margin: -10,
  boxSizing: 'content-box',
  maskImage: `linear-gradient(to right, ${FADE}), linear-gradient(to bottom, ${FADE})`,
  maskComposite: 'intersect',
} as const

export function BlurBoxPreview({
  videoRef,
  rawMediaUrl,
  previewFrameUrl,
  coverUrl,
  blurBox,
  captions,
  notes,
  subtitleText,
  subtitleScale = 1,
  subtitleColor = 'auto',
  downloadingPreview = false,
  onDownloadPreview,
  onChange,
  speechSubtitles = true,
  onSpeechSubtitlesChange,
}: BlurBoxPreviewProps) {
  const modalVideoRef = useRef<HTMLVideoElement | null>(null)
  const modalStartRef = useRef(0)
  const [isPlaying, setIsPlaying] = useState(false)
  const [isMuted, setIsMuted] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const [showSubPreview, setShowSubPreview] = useState(true)
  const [seeThrough, setSeeThrough] = useState(false)
  const [mediaDims, setMediaDims] = useState<{ w: number; h: number } | null>(null)

  const [modalOpen, setModalOpen] = useState(false)
  const [modalPlaying, setModalPlaying] = useState(false)
  const [modalMuted, setModalMuted] = useState(false)
  const [modalTime, setModalTime] = useState(0)
  const [modalDuration, setModalDuration] = useState(0)

  // Only real video / extracted frame decide the aspect ratio. The Douyin cover can be 9:16 for a 16:9 video.
  const hasRealMedia = Boolean(rawMediaUrl || previewFrameUrl)
  const dims = hasRealMedia ? mediaDims : null
  const isLandscape = dims ? dims.w > dims.h : false
  const stageMaxW = isLandscape ? 'max-w-full' : 'max-w-[340px]'

  useEffect(() => {
    if (!rawMediaUrl && !previewFrameUrl) setMediaDims(null)
  }, [rawMediaUrl, previewFrameUrl])

  // The frame can show long before video metadata arrives, so size the stage from the frame too.
  useEffect(() => {
    if (!previewFrameUrl) return
    const img = new Image()
    img.onload = () => setMediaDims({ w: img.naturalWidth, h: img.naturalHeight })
    img.src = previewFrameUrl
    return () => {
      img.onload = null
    }
  }, [previewFrameUrl])

  useEffect(() => {
    const vid = videoRef.current
    if (!vid) return

    const onPlay = () => setIsPlaying(true)
    const onPause = () => setIsPlaying(false)
    const onTime = () => setCurrentTime(vid.currentTime || 0)
    const onMeta = () => setDuration(vid.duration || 0)

    vid.addEventListener('play', onPlay)
    vid.addEventListener('pause', onPause)
    vid.addEventListener('ended', onPause)
    vid.addEventListener('timeupdate', onTime)
    vid.addEventListener('loadedmetadata', onMeta)

    return () => {
      vid.removeEventListener('play', onPlay)
      vid.removeEventListener('pause', onPause)
      vid.removeEventListener('ended', onPause)
      vid.removeEventListener('timeupdate', onTime)
      vid.removeEventListener('loadedmetadata', onMeta)
    }
  }, [videoRef, rawMediaUrl])

  useEffect(() => {
    if (!modalOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeModal()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modalOpen])

  function openModal() {
    const main = videoRef.current
    if (main) {
      main.pause()
      modalStartRef.current = main.currentTime || 0
    } else {
      modalStartRef.current = 0
    }
    setModalTime(modalStartRef.current)
    setModalOpen(true)
  }

  function closeModal() {
    const modalVid = modalVideoRef.current
    const main = videoRef.current
    if (modalVid) {
      modalVid.pause()
      if (main) {
        main.currentTime = modalVid.currentTime || 0
        setCurrentTime(main.currentTime)
      }
    }
    setModalOpen(false)
  }

  function togglePlay() {
    const vid = videoRef.current
    if (!vid) return
    if (vid.paused) vid.play().catch(() => {})
    else vid.pause()
  }

  function toggleMute() {
    const vid = videoRef.current
    if (!vid) return
    vid.muted = !vid.muted
    setIsMuted(vid.muted)
  }

  function handleSeek(nextTime: number) {
    const vid = videoRef.current
    if (!vid) return
    vid.currentTime = nextTime
    setCurrentTime(nextTime)
  }

  function toggleModalPlay() {
    const vid = modalVideoRef.current
    if (!vid) return
    if (vid.paused) vid.play().catch(() => {})
    else vid.pause()
  }

  function toggleModalMute() {
    const vid = modalVideoRef.current
    if (!vid) return
    vid.muted = !vid.muted
    setModalMuted(vid.muted)
  }

  function handleModalSeek(nextTime: number) {
    const vid = modalVideoRef.current
    if (!vid) return
    vid.currentTime = nextTime
    setModalTime(nextTime)
  }

  function renderBlur(time: number) {
    if (!blurBox.enabled) return null
    return (captions ?? [])
      .filter((c) => c.start_sec <= time && time < c.end_sec)
      .map((c) => (
        <div
          key={`${c.start_sec}-${c.x_pct}-${c.y_pct}`}
          aria-hidden="true"
          style={{
            left: `${c.x_pct * 100}%`,
            top: `${c.y_pct * 100}%`,
            width: `${c.w_pct * 100}%`,
            height: `${c.h_pct * 100}%`,
            ...(seeThrough ? {} : SOFT_EDGE),
          }}
          className={`pointer-events-none absolute z-20 ${
            seeThrough ? 'border-2 border-dashed border-amber-400' : 'backdrop-blur-md'
          }`}
        >
          {seeThrough && c.role && ROLE_LABELS[c.role] && (
            <span className="absolute -top-5 left-0 rounded bg-amber-400 px-1 text-[10px] font-semibold text-black">
              {ROLE_LABELS[c.role]}
            </span>
          )}
        </div>
      ))
  }

  const subColor = resolveSubtitleColor(subtitleColor, captions)

  function withBreaks(text: string) {
    return clauseLines(text, subtitleScale).map((line, i) => (
      <span key={i} className="block">
        {line}
      </span>
    ))
  }

  function renderNotes(time: number) {
    if (!showSubPreview) return null
    const visible = notes.filter((n) => n.th_text.trim() && n.start_sec <= time && time < n.end_sec)
    const inPlace = isLandscape ? [] : visible.filter((n) => n.kind === 'caption')
    const glosses = visible.filter((n) => !inPlace.includes(n))
    return [
      ...inPlace.map((n) => {
        // As the export does: about the size of the text it replaces, a little wider so Thai can wrap.
        const factor = n.size ? Math.min(1.15, Math.max(0.55, (n.size * 1.05) / (0.056 * subtitleScale))) : 1
        const width = Math.max(0.45, Math.min(0.92, (n.w_pct ?? 0) * 1.6)) * 100
        const centre = Math.min(100 - width / 2, Math.max(width / 2, (n.x_pct ?? 0.5) * 100))
        // As the export: the judge may move the Thai just above or below the text it replaces.
        const half = ((n.h_pct ?? 0) / 2) * 100
        const shift =
          n.placement === 'above' ? `calc(${(n.y_pct * 100 - half).toFixed(2)}% - 0.5em)` : n.placement === 'below'
            ? `calc(${(n.y_pct * 100 + half).toFixed(2)}% + 0.5em)` : null
        return (
          <p
            key={`${n.start_sec}-${n.zh_text}`}
            lang="th"
            className={`pointer-events-none absolute z-30 -translate-x-1/2 ${
              n.placement === 'above' ? '-translate-y-full' : n.placement === 'below' ? '' : '-translate-y-1/2'
            }`}
            style={{
              top: shift ?? `${n.y_pct * 100}%`,
              left: `${centre}%`,
              width: `${width}%`,
              ...subtitleTextStyle(subtitleColor === 'auto' && n.color ? n.color : subColor, subtitleScale, factor),
            }}
          >
            {withBreaks(n.th_text)}
          </p>
        )
      }),
      ...glosses.map((n, i) => (
        <div
          key={`${n.start_sec}-${n.zh_text}`}
          lang="th"
          style={{ top: `${(n.y_pct + i * 0.06) * 100}%`, fontFamily: 'Itim' }}
          className="pointer-events-none absolute inset-x-3 z-30 text-center"
        >
          <span className="inline-block rounded-md bg-black/70 px-2 py-0.5 text-xs text-white">
            {n.th_text}
          </span>
        </div>
      )),
    ]
  }

  function renderSubtitle() {
    if (!showSubPreview || !speechSubtitles) return null
    return (
      // Same place as the export: its bottom edge at 70% of the picture.
      <p
        lang="th"
        style={{ ...(isLandscape ? { top: '78%' } : { bottom: '30%' }), ...subtitleTextStyle(subColor, subtitleScale) }}
        className="pointer-events-none absolute inset-x-[6%] z-30"
      >
        {withBreaks(subtitleText.trim() || 'ตัวอย่างคำบรรยายภาษาไทย')}
      </p>
    )
  }

  function renderPlaceholder() {
    return (
      <div className="relative flex h-full w-full flex-col items-center justify-center gap-3 overflow-hidden bg-[#121216] p-6 text-center text-sm text-zinc-300">
        {coverUrl && (
          <img
            src={coverUrl}
            alt=""
            aria-hidden="true"
            className="absolute inset-0 h-full w-full scale-110 object-cover opacity-20 blur-sm"
          />
        )}
        <div className="relative z-10 flex flex-col items-center gap-3">
          {downloadingPreview ? (
            <>
              <Loader2 className="h-5 w-5 animate-spin text-indigo-300" />
              <span>Đang tải video gốc để hiển thị đúng tỉ lệ...</span>
            </>
          ) : (
            <>
              <span className="text-xs text-slate-400">
                Ảnh bìa Douyin có thể sai tỉ lệ so với video thật.
              </span>
              {onDownloadPreview && (
                <button
                  type="button"
                  onClick={onDownloadPreview}
                  className="inline-flex items-center gap-2 rounded-lg bg-zinc-50 px-4 py-2 text-xs font-semibold text-zinc-950 transition-colors hover:bg-white"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>Tải video xem trước</span>
                </button>
              )}
            </>
          )}
        </div>
      </div>
    )
  }

  function renderMedia(large: boolean) {
    if (rawMediaUrl) {
      return (
        <video
          ref={large ? modalVideoRef : videoRef}
          src={rawMediaUrl}
          poster={previewFrameUrl || undefined}
          playsInline
          preload="metadata"
          onLoadedMetadata={(e) => {
            const v = e.currentTarget
            if (v.videoWidth > 0 && v.videoHeight > 0) {
              setMediaDims({ w: v.videoWidth, h: v.videoHeight })
            }
            if (large) {
              setModalDuration(v.duration || 0)
              if (modalStartRef.current > 0) v.currentTime = modalStartRef.current
            }
          }}
          onPlay={large ? () => setModalPlaying(true) : undefined}
          onPause={large ? () => setModalPlaying(false) : undefined}
          onEnded={large ? () => setModalPlaying(false) : undefined}
          onTimeUpdate={large ? (e) => setModalTime(e.currentTarget.currentTime || 0) : undefined}
          className="h-full w-full bg-black object-contain"
        />
      )
    }
    if (previewFrameUrl) {
      return (
        <img
          src={previewFrameUrl}
          alt="Khung hình xem trước"
          onLoad={(e) => {
            const img = e.currentTarget
            if (img.naturalWidth > 0 && img.naturalHeight > 0) {
              setMediaDims({ w: img.naturalWidth, h: img.naturalHeight })
            }
          }}
          className="h-full w-full bg-black object-contain"
        />
      )
    }
    return renderPlaceholder()
  }

  const modalAspect = dims ? dims.w / dims.h : 16 / 9

  return (
    <div className="flex flex-col gap-3">
      {/* Top toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-[#121216] px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
          <label className="flex items-center gap-2.5 text-sm font-medium text-slate-200">
            <input
              type="checkbox"
              checked={blurBox.enabled}
              onChange={() => onChange({ enabled: !blurBox.enabled })}
              className="h-4 w-4 rounded border-slate-600 bg-slate-800 text-indigo-500 focus:ring-indigo-500"
            />
            <span>Tự làm mờ chữ Trung</span>
          </label>

          {onSpeechSubtitlesChange && (
            <label
              className="flex items-center gap-2.5 text-sm font-medium text-slate-200"
              title="Tắt khi âm thanh chỉ là nhạc nền: lời bài hát không phải lời của video"
            >
              <input
                type="checkbox"
                checked={speechSubtitles}
                onChange={() => onSpeechSubtitlesChange(!speechSubtitles)}
                className="h-4 w-4 rounded border-slate-600 bg-slate-800 text-indigo-500 focus:ring-indigo-500"
              />
              <span>Phụ đề lời nói</span>
            </label>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setSeeThrough((v) => !v)}
            title="Chỉ hiện viền để kiểm tra vùng mờ có khớp chữ Trung không"
            aria-pressed={seeThrough}
            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition ${
              seeThrough
                ? 'border-indigo-400 bg-indigo-500/20 text-indigo-100'
                : 'border-slate-700 bg-slate-800/80 text-slate-300 hover:border-slate-600 hover:text-white'
            }`}
          >
            <Square className="h-3.5 w-3.5" />
            <span>Chỉ viền</span>
          </button>

          <button
            type="button"
            onClick={openModal}
            disabled={!hasRealMedia}
            title="Phóng to video"
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 px-2 py-1 text-xs text-slate-300 transition hover:border-slate-600 hover:text-white disabled:opacity-40"
          >
            <Maximize2 className="h-3.5 w-3.5" />
            <span>Phóng to</span>
          </button>

          <button
            type="button"
            onClick={() => setShowSubPreview((v) => !v)}
            title="Hiện/ẩn xem trước phụ đề Thái"
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 px-2 py-1 text-xs text-slate-300 transition hover:border-slate-600 hover:text-white"
          >
            {showSubPreview ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
            <span>Sub Thái</span>
          </button>
        </div>
      </div>

      {!speechSubtitles && (
        <p className="text-xs text-zinc-400">
          Lời nói không được chèn vào video, chỉ còn chữ Thái thay cho phụ đề trên hình. Dùng cho video chỉ có nhạc nền.
        </p>
      )}

      {/* Adaptive Aspect-Ratio Stage: sized only from the real video / extracted frame */}
      <div
        style={{ aspectRatio: dims ? `${dims.w} / ${dims.h}` : '16 / 9', containerType: 'size' }}
        className={`relative mx-auto w-full ${hasRealMedia ? stageMaxW : 'max-w-full'} overflow-hidden rounded-xl border border-white/[0.1] bg-black`}
      >
        {renderMedia(false)}

        {hasRealMedia && !modalOpen && (
          <>
            {renderBlur(currentTime)}
            {renderNotes(currentTime)}
            {renderSubtitle()}
          </>
        )}

        {dims && (
          <span className="pointer-events-none absolute right-2 top-2 z-30 rounded-md bg-black/65 px-1.5 py-0.5 text-[10px] font-semibold text-slate-200 tabular-nums">
            {ratioLabel(dims.w, dims.h)}
          </span>
        )}
      </div>

      {/* External Video Playback Bar (avoids pointer conflict with blur box) */}
      {rawMediaUrl && !modalOpen && (
        <Controls
          className={`mx-auto flex w-full ${stageMaxW} items-center gap-2.5 rounded-xl border border-white/[0.08] bg-[#121216] px-3 py-2`}
          playing={isPlaying}
          time={currentTime}
          duration={duration}
          muted={isMuted}
          onToggle={togglePlay}
          onSeek={handleSeek}
          onMute={toggleMute}
        />
      )}

      {blurBox.enabled && (
        <p className={`mx-auto w-full ${stageMaxW} text-xs text-slate-400`}>
          {captions === null
            ? 'Chưa dò phụ đề Trung. App sẽ tự dò khi dịch hoặc khi xuất video.'
            : captions.length === 0
              ? 'Không thấy phụ đề Trung nào trùng lời thoại nên không cần làm mờ.'
              : 'Vùng mờ tự chạy theo từng câu phụ đề Trung.'}
        </p>
      )}

      {/* Zoomed preview modal */}
      {modalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Xem video phóng to"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 sm:p-6"
        >
          <div className="flex max-h-full w-full max-w-5xl flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300">
              <span>Xem phóng to</span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setSeeThrough((v) => !v)}
                  aria-pressed={seeThrough}
                  className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 transition ${
                    seeThrough
                      ? 'border-indigo-400 bg-indigo-500/20 text-indigo-100'
                      : 'border-slate-600 bg-slate-800/80 text-slate-200 hover:text-white'
                  }`}
                >
                  <Square className="h-3.5 w-3.5" />
                  <span>Chỉ viền</span>
                </button>
                <button
                  type="button"
                  onClick={closeModal}
                  aria-label="Đóng"
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-600 bg-slate-800/80 px-2 py-1 text-slate-200 transition hover:text-white"
                >
                  <X className="h-3.5 w-3.5" />
                  <span>Đóng</span>
                </button>
              </div>
            </div>

            <div
              style={{
                aspectRatio: `${modalAspect}`,
                width: `min(100%, calc(72vh * ${modalAspect}))`,
                containerType: 'size',
              }}
              className="relative mx-auto overflow-hidden rounded-2xl border border-slate-700 bg-black"
            >
              {renderMedia(true)}
              {renderBlur(modalTime)}
              {renderNotes(modalTime)}
              {renderSubtitle()}
            </div>

            {rawMediaUrl && (
              <Controls
                className="mx-auto flex w-full max-w-2xl items-center gap-2.5 rounded-xl border border-white/[0.12] bg-[#121216] px-3 py-2"
                playing={modalPlaying}
                time={modalTime}
                duration={modalDuration}
                muted={modalMuted}
                onToggle={toggleModalPlay}
                onSeek={handleModalSeek}
                onMute={toggleModalMute}
              />
            )}
          </div>
        </div>
      )}
    </div>
  )
}
