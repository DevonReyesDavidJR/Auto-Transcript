import { useEffect, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent, RefObject } from 'react'
import { Eye, EyeOff, Pause, Play, RotateCcw, Save, Volume2, VolumeX } from 'lucide-react'
import { formatTimestamp } from '../api'
import type { BlurBox } from '../api'

type DragMode = 'move' | 'nw' | 'ne' | 'sw' | 'se' | 'n' | 's' | 'w' | 'e'

interface DragState {
  mode: DragMode
  startX: number
  startY: number
  initial: BlurBox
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
  onChange: (next: BlurBox) => void
  onCommit: (next: BlurBox) => void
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

export function BlurBoxPreview({
  videoRef,
  rawMediaUrl,
  previewFrameUrl,
  coverUrl,
  blurBox,
  subtitleText,
  saving = false,
  savedAt = null,
  onChange,
  onCommit,
}: BlurBoxPreviewProps) {
  const stageRef = useRef<HTMLDivElement | null>(null)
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
  const [mediaDims, setMediaDims] = useState<{ w: number; h: number }>({ w: 9, h: 16 })

  const isLandscape = mediaDims.w > mediaDims.h
  const stageMaxW = isLandscape ? 'max-w-full' : 'max-w-[340px]'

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

  function startDrag(mode: DragMode, e: ReactPointerEvent<HTMLElement>) {
    if (!blurBox.enabled) return
    e.preventDefault()
    e.stopPropagation()
    e.currentTarget.setPointerCapture(e.pointerId)
    dragRef.current = {
      mode,
      startX: e.clientX,
      startY: e.clientY,
      initial: { ...blurBox },
    }
  }

  function onDragMove(e: ReactPointerEvent<HTMLElement>) {
    const drag = dragRef.current
    const stage = stageRef.current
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
    if (vid.paused) {
      vid.play().catch(() => {})
    } else {
      vid.pause()
    }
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

  const poster = previewFrameUrl || coverUrl || undefined

  // The poster can show long before video metadata arrives, so size the stage from the frame too.
  useEffect(() => {
    if (!previewFrameUrl) return
    const img = new Image()
    img.onload = () => setMediaDims({ w: img.naturalWidth, h: img.naturalHeight })
    img.src = previewFrameUrl
    return () => {
      img.onload = null
    }
  }, [previewFrameUrl])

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

        <div className="flex items-center gap-1.5">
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

      {/* Adaptive Aspect-Ratio Stage (9:16, 16:9, or native video dimensions) */}
      <div
        ref={stageRef}
        style={{ aspectRatio: `${mediaDims.w} / ${mediaDims.h}` }}
        className={`relative mx-auto w-full ${stageMaxW} overflow-hidden rounded-2xl border border-slate-800 bg-black shadow-2xl select-none touch-none`}
      >
        {rawMediaUrl ? (
          <video
            ref={videoRef}
            src={rawMediaUrl}
            poster={poster}
            playsInline
            preload="metadata"
            onLoadedMetadata={(e) => {
              const v = e.currentTarget
              if (v.videoWidth > 0 && v.videoHeight > 0) {
                setMediaDims({ w: v.videoWidth, h: v.videoHeight })
              }
            }}
            className="h-full w-full object-contain bg-black"
          />
        ) : poster ? (
          <img
            src={poster}
            alt="Khung hình xem trước"
            onLoad={(e) => {
              const img = e.currentTarget
              if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                setMediaDims({ w: img.naturalWidth, h: img.naturalHeight })
              }
            }}
            className="h-full w-full object-contain bg-black"
          />
        ) : (
          <div className="flex h-full w-full flex-col items-center justify-center gap-2 bg-slate-900 p-6 text-center text-sm text-slate-400">
            <span>Chưa có video gốc</span>
            <span className="text-xs text-slate-500">
              Nhấn &ldquo;Tải &amp; Dịch&rdquo; để tải video và tách lời thoại.
            </span>
          </div>
        )}

        {/* Interactive Blur Box */}
        {blurBox.enabled && (
          <div
            role="region"
            aria-label="Vùng làm mờ chữ Trung"
            onPointerDown={(e) => startDrag('move', e)}
            onPointerMove={onDragMove}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
            style={{
              left: `${blurBox.x_pct * 100}%`,
              top: `${blurBox.y_pct * 100}%`,
              width: `${blurBox.w_pct * 100}%`,
              height: `${blurBox.h_pct * 100}%`,
            }}
            className="absolute z-20 cursor-move rounded-md border-2 border-indigo-400 bg-slate-950/35 backdrop-blur-md shadow-[0_0_0_1px_rgba(15,23,42,0.8)]"
          >
            <div className="pointer-events-none flex h-full w-full items-center justify-center px-2">
              <span className="rounded bg-indigo-600/90 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-white shadow">
                VÙNG LÀM MỜ
              </span>
            </div>

            {/* Corner Resize Handles */}
            <div
              onPointerDown={(e) => startDrag('nw', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -left-2 -top-2 h-4 w-4 cursor-nwse-resize rounded-full border-2 border-white bg-indigo-500 shadow"
            />
            <div
              onPointerDown={(e) => startDrag('ne', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -right-2 -top-2 h-4 w-4 cursor-nesw-resize rounded-full border-2 border-white bg-indigo-500 shadow"
            />
            <div
              onPointerDown={(e) => startDrag('sw', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -bottom-2 -left-2 h-4 w-4 cursor-nesw-resize rounded-full border-2 border-white bg-indigo-500 shadow"
            />
            <div
              onPointerDown={(e) => startDrag('se', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -bottom-2 -right-2 h-4 w-4 cursor-nwse-resize rounded-full border-2 border-white bg-indigo-500 shadow"
            />

            {/* Edge Resize Handles */}
            <div
              onPointerDown={(e) => startDrag('n', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -top-1.5 left-1/2 h-2.5 w-8 -translate-x-1/2 cursor-ns-resize rounded-full bg-indigo-400/90"
            />
            <div
              onPointerDown={(e) => startDrag('s', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -bottom-1.5 left-1/2 h-2.5 w-8 -translate-x-1/2 cursor-ns-resize rounded-full bg-indigo-400/90"
            />
            <div
              onPointerDown={(e) => startDrag('w', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -left-1.5 top-1/2 h-8 w-2.5 -translate-y-1/2 cursor-ew-resize rounded-full bg-indigo-400/90"
            />
            <div
              onPointerDown={(e) => startDrag('e', e)}
              onPointerMove={onDragMove}
              onPointerUp={endDrag}
              onPointerCancel={endDrag}
              className="absolute -right-1.5 top-1/2 h-8 w-2.5 -translate-y-1/2 cursor-ew-resize rounded-full bg-indigo-400/90"
            />
          </div>
        )}

        {/* Live Thai Subtitle Preview */}
        {showSubPreview && (
          <div
            style={{ top: isLandscape ? '86%' : '75%' }}
            className="pointer-events-none absolute inset-x-3 z-30 flex -translate-y-1/2 justify-center"
          >
            <div
              className="max-w-[92%] rounded-lg bg-black/60 px-3 py-1.5 text-center text-sm font-bold leading-snug text-amber-300 shadow-lg"
              style={{
                textShadow: '0 1px 3px rgba(0,0,0,0.95), 0 0 6px rgba(0,0,0,0.8)',
              }}
            >
              {subtitleText.trim() || 'ตัวอย่างคำบรรยายภาษาไทย'}
            </div>
          </div>
        )}
      </div>

      {/* External Video Playback Bar (avoids pointer conflict with blur box) */}
      {rawMediaUrl && (
        <div className={`mx-auto flex w-full ${stageMaxW} items-center gap-2.5 rounded-xl border border-slate-800 bg-slate-900/90 px-3 py-2`}>
          <button
            type="button"
            onClick={togglePlay}
            aria-label={isPlaying ? 'Tạm dừng video' : 'Phát video'}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-white transition hover:bg-indigo-500"
          >
            {isPlaying ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
          </button>

          <input
            type="range"
            min={0}
            max={duration || 1}
            step={0.1}
            value={Math.min(currentTime, duration || 1)}
            onChange={(e) => handleSeek(Number(e.target.value))}
            aria-label="Thanh thời gian video"
            className="h-1.5 flex-1 accent-indigo-500"
          />

          <span className="shrink-0 text-[11px] text-slate-400 tabular-nums">
            {formatTimestamp(currentTime)}
          </span>

          <button
            type="button"
            onClick={toggleMute}
            aria-label={isMuted ? 'Bật tiếng' : 'Tắt tiếng'}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-slate-400 transition hover:bg-slate-800 hover:text-slate-100"
          >
            {isMuted ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
          </button>
        </div>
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
    </div>
  )
}
