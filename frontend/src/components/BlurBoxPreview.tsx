import { useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, RefObject } from 'react'
import {
  Download,
  Eye,
  EyeOff,
  Loader2,
  Maximize2,
  Pause,
  Play,
  RotateCcw,
  Save,
  Square,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import { formatTimestamp } from '../api'
import type { BlurBox } from '../api'

type DragMode = 'move' | 'nw' | 'ne' | 'sw' | 'se' | 'n' | 's' | 'w' | 'e'

interface DragState {
  mode: DragMode
  startX: number
  startY: number
  initial: BlurBox
  stage: HTMLElement | null
}

interface BlurBoxPreviewProps {
  videoRef: RefObject<HTMLVideoElement | null>
  rawMediaUrl: string | null
  previewFrameUrl: string | null
  coverUrl: string
  blurBox: BlurBox
  subtitleText: string
  saving?: boolean
  savedAt?: number | null
  downloadingPreview?: boolean
  onDownloadPreview?: () => void
  onChange: (next: BlurBox) => void
  onCommit: (next: BlurBox) => void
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

const MIN_W = 0.08
const MIN_H = 0.04

const DEFAULT_BOX: BlurBox = {
  enabled: true,
  x_pct: 0.05,
  y_pct: 0.72,
  w_pct: 0.9,
  h_pct: 0.14,
}

function clamp(val: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, val))
}

function round4(val: number): number {
  return Math.round(val * 10000) / 10000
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
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-white transition hover:bg-indigo-500"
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

export function BlurBoxPreview({
  videoRef,
  rawMediaUrl,
  previewFrameUrl,
  coverUrl,
  blurBox,
  subtitleText,
  saving = false,
  savedAt = null,
  downloadingPreview = false,
  onDownloadPreview,
  onChange,
  onCommit,
}: BlurBoxPreviewProps) {
  const stageRef = useRef<HTMLDivElement | null>(null)
  const modalStageRef = useRef<HTMLDivElement | null>(null)
  const modalVideoRef = useRef<HTMLVideoElement | null>(null)
  const modalStartRef = useRef(0)
  const dragRef = useRef<DragState | null>(null)
  const latestBoxRef = useRef<BlurBox>(blurBox)

  useEffect(() => {
    latestBoxRef.current = blurBox
  }, [blurBox])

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

  function startDrag(
    mode: DragMode,
    e: ReactPointerEvent<HTMLElement>,
    stage: RefObject<HTMLDivElement | null>,
  ) {
    if (!blurBox.enabled) return
    e.preventDefault()
    e.stopPropagation()
    e.currentTarget.setPointerCapture(e.pointerId)
    dragRef.current = {
      mode,
      startX: e.clientX,
      startY: e.clientY,
      initial: { ...blurBox },
      stage: stage.current,
    }
  }

  function onDragMove(e: ReactPointerEvent<HTMLElement>) {
    const drag = dragRef.current
    const stage = drag?.stage
    if (!drag || !stage) return
    const rect = stage.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return

    const dx = (e.clientX - drag.startX) / rect.width
    const dy = (e.clientY - drag.startY) / rect.height
    const init = drag.initial

    let x = init.x_pct
    let y = init.y_pct
    let w = init.w_pct
    let h = init.h_pct

    if (drag.mode === 'move') {
      x = clamp(init.x_pct + dx, 0, 1 - init.w_pct)
      y = clamp(init.y_pct + dy, 0, 1 - init.h_pct)
    } else {
      const right = init.x_pct + init.w_pct
      const bottom = init.y_pct + init.h_pct

      if (drag.mode.includes('w')) {
        const nextX = clamp(init.x_pct + dx, 0, right - MIN_W)
        w = right - nextX
        x = nextX
      }
      if (drag.mode.includes('e')) {
        w = clamp(init.w_pct + dx, MIN_W, 1 - init.x_pct)
      }
      if (drag.mode.includes('n')) {
        const nextY = clamp(init.y_pct + dy, 0, bottom - MIN_H)
        h = bottom - nextY
        y = nextY
      }
      if (drag.mode.includes('s')) {
        h = clamp(init.h_pct + dy, MIN_H, 1 - init.y_pct)
      }
    }

    const next: BlurBox = {
      enabled: init.enabled,
      x_pct: round4(clamp(x, 0, 1 - MIN_W)),
      y_pct: round4(clamp(y, 0, 1 - MIN_H)),
      w_pct: round4(clamp(w, MIN_W, 1)),
      h_pct: round4(clamp(h, MIN_H, 1)),
    }
    latestBoxRef.current = next
    onChange(next)
  }

  function endDrag(e: ReactPointerEvent<HTMLElement>) {
    if (!dragRef.current) return
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId)
    }
    dragRef.current = null
    onCommit(latestBoxRef.current)
  }

  function toggleEnabled() {
    const next = { ...blurBox, enabled: !blurBox.enabled }
    onChange(next)
    onCommit(next)
  }

  function resetBox() {
    const next = { ...DEFAULT_BOX, enabled: true }
    onChange(next)
    onCommit(next)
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

  function renderBlurBox(stage: RefObject<HTMLDivElement | null>) {
    if (!blurBox.enabled) return null
    const handle = (mode: DragMode) => ({
      onPointerDown: (e: ReactPointerEvent<HTMLElement>) => startDrag(mode, e, stage),
      onPointerMove: onDragMove,
      onPointerUp: endDrag,
      onPointerCancel: endDrag,
    })
    return (
      <div
        role="region"
        aria-label="Vùng làm mờ chữ Trung"
        {...handle('move')}
        style={{
          left: `${blurBox.x_pct * 100}%`,
          top: `${blurBox.y_pct * 100}%`,
          width: `${blurBox.w_pct * 100}%`,
          height: `${blurBox.h_pct * 100}%`,
        }}
        className={`absolute z-20 cursor-move rounded-md border-2 border-indigo-400 shadow-[0_0_0_1px_rgba(15,23,42,0.8)] ${
          seeThrough ? 'border-dashed bg-indigo-500/10' : 'bg-slate-950/35 backdrop-blur-md'
        }`}
      >
        {!seeThrough && (
          <div className="pointer-events-none flex h-full w-full items-center justify-center px-2">
            <span className="rounded bg-indigo-600/90 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-white shadow">
              VÙNG LÀM MỜ
            </span>
          </div>
        )}

        <div {...handle('nw')} className="absolute -left-2 -top-2 h-4 w-4 cursor-nwse-resize rounded-full border-2 border-white bg-indigo-500 shadow" />
        <div {...handle('ne')} className="absolute -right-2 -top-2 h-4 w-4 cursor-nesw-resize rounded-full border-2 border-white bg-indigo-500 shadow" />
        <div {...handle('sw')} className="absolute -bottom-2 -left-2 h-4 w-4 cursor-nesw-resize rounded-full border-2 border-white bg-indigo-500 shadow" />
        <div {...handle('se')} className="absolute -bottom-2 -right-2 h-4 w-4 cursor-nwse-resize rounded-full border-2 border-white bg-indigo-500 shadow" />

        <div {...handle('n')} className="absolute -top-1.5 left-1/2 h-2.5 w-8 -translate-x-1/2 cursor-ns-resize rounded-full bg-indigo-400/90" />
        <div {...handle('s')} className="absolute -bottom-1.5 left-1/2 h-2.5 w-8 -translate-x-1/2 cursor-ns-resize rounded-full bg-indigo-400/90" />
        <div {...handle('w')} className="absolute -left-1.5 top-1/2 h-8 w-2.5 -translate-y-1/2 cursor-ew-resize rounded-full bg-indigo-400/90" />
        <div {...handle('e')} className="absolute -right-1.5 top-1/2 h-8 w-2.5 -translate-y-1/2 cursor-ew-resize rounded-full bg-indigo-400/90" />
      </div>
    )
  }

  function renderSubtitle() {
    if (!showSubPreview) return null
    return (
      <div
        style={{ top: isLandscape ? '86%' : '75%' }}
        className="pointer-events-none absolute inset-x-3 z-30 flex -translate-y-1/2 justify-center"
      >
        <div
          className="max-w-[92%] rounded-lg bg-black/60 px-3 py-1.5 text-center text-sm font-bold leading-snug text-amber-300 shadow-lg"
          style={{ textShadow: '0 1px 3px rgba(0,0,0,0.95), 0 0 6px rgba(0,0,0,0.8)' }}
        >
          {subtitleText.trim() || 'ตัวอย่างคำบรรยายภาษาไทย'}
        </div>
      </div>
    )
  }

  function renderPlaceholder() {
    return (
      <div className="relative flex h-full w-full flex-col items-center justify-center gap-3 overflow-hidden bg-slate-900 p-6 text-center text-sm text-slate-300">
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
                Ảnh bìa Douyin có thể sai tỉ lệ so với video thật nên chưa thể căn vùng làm mờ.
              </span>
              {onDownloadPreview && (
                <button
                  type="button"
                  onClick={onDownloadPreview}
                  className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500"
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
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-900/90 px-3 py-2.5">
        <label className="flex items-center gap-2.5 text-sm font-medium text-slate-200">
          <input
            type="checkbox"
            checked={blurBox.enabled}
            onChange={toggleEnabled}
            className="h-4 w-4 rounded border-slate-600 bg-slate-800 text-indigo-500 focus:ring-indigo-500"
          />
          <span>Làm mờ chữ Trung</span>
        </label>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setSeeThrough((v) => !v)}
            title="Chỉ hiện viền để nhìn rõ chữ Trung bên dưới khi căn vùng mờ"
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
            title="Phóng to để căn vùng làm mờ chính xác hơn"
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

          <button
            type="button"
            onClick={resetBox}
            title="Đặt lại vùng mờ mặc định"
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 px-2 py-1 text-xs text-slate-300 transition hover:border-slate-600 hover:text-white"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>Mặc định</span>
          </button>
        </div>
      </div>

      {/* Adaptive Aspect-Ratio Stage: sized only from the real video / extracted frame */}
      <div
        ref={stageRef}
        style={{ aspectRatio: dims ? `${dims.w} / ${dims.h}` : '16 / 9' }}
        className={`relative mx-auto w-full ${hasRealMedia ? stageMaxW : 'max-w-full'} overflow-hidden rounded-2xl border border-slate-800 bg-black shadow-2xl select-none touch-none`}
      >
        {renderMedia(false)}

        {hasRealMedia && !modalOpen && (
          <>
            {renderBlurBox(stageRef)}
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
          className={`mx-auto flex w-full ${stageMaxW} items-center gap-2.5 rounded-xl border border-slate-800 bg-slate-900/90 px-3 py-2`}
          playing={isPlaying}
          time={currentTime}
          duration={duration}
          muted={isMuted}
          onToggle={togglePlay}
          onSeek={handleSeek}
          onMute={toggleMute}
        />
      )}

      {/* Coordinates & save status */}
      <div className={`mx-auto flex w-full ${stageMaxW} items-center justify-between text-xs text-slate-400 tabular-nums`}>
        <span>
          X {(blurBox.x_pct * 100).toFixed(0)}% · Y {(blurBox.y_pct * 100).toFixed(0)}% · W{' '}
          {(blurBox.w_pct * 100).toFixed(0)}% · H {(blurBox.h_pct * 100).toFixed(0)}%
        </span>
        <span className="inline-flex items-center gap-1 text-slate-300">
          {saving ? (
            <>
              <Save className="h-3.5 w-3.5 animate-pulse text-indigo-400" />
              Đang lưu...
            </>
          ) : savedAt ? (
            <span className="text-emerald-400">Đã lưu vùng mờ</span>
          ) : (
            <span>Kéo thả để chỉnh</span>
          )}
        </span>
      </div>

      {/* Zoomed alignment modal */}
      {modalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Căn vùng làm mờ ở chế độ phóng to"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 sm:p-6"
        >
          <div className="flex max-h-full w-full max-w-5xl flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300">
              <span className="tabular-nums">
                X {(blurBox.x_pct * 100).toFixed(1)}% · Y {(blurBox.y_pct * 100).toFixed(1)}% · W{' '}
                {(blurBox.w_pct * 100).toFixed(1)}% · H {(blurBox.h_pct * 100).toFixed(1)}%
              </span>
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
              ref={modalStageRef}
              style={{
                aspectRatio: `${modalAspect}`,
                width: `min(100%, calc(72vh * ${modalAspect}))`,
              }}
              className="relative mx-auto overflow-hidden rounded-2xl border border-slate-700 bg-black select-none touch-none"
            >
              {renderMedia(true)}
              {renderBlurBox(modalStageRef)}
              {renderSubtitle()}
            </div>

            {rawMediaUrl && (
              <Controls
                className="mx-auto flex w-full max-w-2xl items-center gap-2.5 rounded-xl border border-slate-700 bg-slate-900/90 px-3 py-2"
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
