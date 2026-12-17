import type { CSSProperties } from 'react'
import type { CaptionBox } from '../api'

/** Export size: 5.6% of the frame's short side, times the user's scale (backend/pipeline/orchestrator.py). */
const BASE_CQMIN = 5.6

export const PRESET_COLORS = [
  { value: '#FFFFFF', label: 'Trắng' },
  { value: '#FFE600', label: 'Vàng' },
] as const

/** Black around light text, white around dark text — the same rule the export uses. */
export function outlineFor(hex: string): string {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
  return 0.299 * r + 0.587 * g + 0.114 * b >= 110 ? '#000000' : '#FFFFFF'
}

/** The colour the original captions are mostly written in, weighted by time on screen. */
export function captionColor(captions: CaptionBox[] | null | undefined): string {
  const votes = new Map<string, number>()
  for (const c of captions ?? []) {
    if (c.color) votes.set(c.color, (votes.get(c.color) ?? 0) + Math.max(0.1, c.end_sec - c.start_sec))
  }
  const near = (a: string, b: string) =>
    [1, 3, 5].every((i) => Math.abs(parseInt(a.slice(i, i + 2), 16) - parseInt(b.slice(i, i + 2), 16)) <= 40)
  let best = ''
  let bestScore = 0
  for (const c of votes.keys()) {
    let score = 0
    for (const [other, w] of votes) if (near(c, other)) score += w
    if (score > bestScore) [best, bestScore] = [c, score]
  }
  return best
}

/** Resolve the setting ("auto" or a hex colour) for one video. */
export function resolveSubtitleColor(setting: string, captions?: CaptionBox[] | null): string {
  if (setting && setting !== 'auto') return setting
  return captionColor(captions) || '#FFFFFF'
}

/**
 * Text style matching the exported subtitle. Sizes are in cqmin, so the element must sit inside a
 * container with `container-type: size` that has the video frame's proportions.
 */
export function subtitleTextStyle(color: string, scale: number, sizeFactor = 1): CSSProperties {
  const outline = outlineFor(color)
  return {
    fontFamily: "'Kanit', 'Leelawadee UI', sans-serif",
    fontWeight: 700,
    fontSize: `${(BASE_CQMIN * scale * sizeFactor).toFixed(2)}cqmin`,
    lineHeight: 1.3,
    color,
    WebkitTextStroke: `0.16em ${outline}`,
    paintOrder: 'stroke fill',
    textShadow: outline === '#000000' ? '0 0.05em 0.16em rgba(0,0,0,0.45)' : 'none',
    textWrap: 'balance',
    textAlign: 'center',
  } as CSSProperties
}

/**
 * Thai puts a space between clauses, and the export breaks a two-line subtitle there when the halves
 * are close in length. The preview does the same, so it wraps like the video.
 */
export function clauseLines(text: string, scale = 1): string[] {
  const flat = text.trim()
  // Letters that take width (Thai vowel and tone marks above and below do not), against the row's room:
  // 88% of the width at about half an em per letter.
  const letters = flat.replace(/[\u0E31\u0E34-\u0E3A\u0E47-\u0E4E]/g, '').length
  if (letters <= 0.88 / (((BASE_CQMIN * scale) / 100) * 0.52)) return [flat]
  let best = -1
  for (let i = flat.indexOf(' '); i !== -1; i = flat.indexOf(' ', i + 1)) {
    if (best === -1 || Math.abs(i - flat.length / 2) < Math.abs(best - flat.length / 2)) best = i
  }
  if (best === -1) return [flat]
  const [a, b] = [flat.slice(0, best).trim(), flat.slice(best + 1).trim()]
  return a && b && Math.max(a.length, b.length) <= 0.62 * flat.length ? [a, b] : [flat]
}
