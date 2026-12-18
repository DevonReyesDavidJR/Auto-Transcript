import { useState } from 'react'
import type { FormEvent } from 'react'
import { Loader2, Play, ShieldAlert, X } from 'lucide-react'
import type { MusicFilter } from '../api'

const FIELD =
  'w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none'
const LABEL = 'mb-1.5 block text-xs font-medium text-zinc-300'
const CHIP = 'rounded-full border px-3 py-1 text-xs font-medium transition-colors'

/** Keywords, age, likes and length for a Douyin search, with the search buttons (Nhạc Trung, Phim lẻ). */
export function SearchPanel({
  filter,
  onEdit,
  onSave,
  busy,
  scanning,
  onRun,
  message,
  needsVerification,
}: {
  filter: MusicFilter
  /** A change still being typed; saved on blur. */
  onEdit: (next: MusicFilter) => void
  onSave: (next: MusicFilter) => void
  busy: boolean
  scanning: boolean
  onRun: (interactive: boolean) => void
  message: string
  needsVerification: boolean
}) {
  const [newKeyword, setNewKeyword] = useState('')

  function addKeyword(e: FormEvent) {
    e.preventDefault()
    const word = newKeyword.trim()
    if (!word || filter.keywords.includes(word)) return
    setNewKeyword('')
    onSave({ ...filter, keywords: [...filter.keywords, word] })
  }

  return (
    <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-4">
      <div>
        <span className={LABEL}>Từ khoá tìm trên Douyin</span>
        <div className="flex flex-wrap items-center gap-1.5">
          {filter.keywords.map((word) => (
            <span key={word} className="inline-flex items-center gap-1 rounded-full bg-white/[0.07] py-1 pl-3 pr-1 text-xs text-zinc-100">
              {word}
              <button
                type="button"
                aria-label={`Bỏ từ khoá ${word}`}
                onClick={() => onSave({ ...filter, keywords: filter.keywords.filter((w) => w !== word) })}
                className="rounded-full p-0.5 text-zinc-400 hover:bg-white/[0.1] hover:text-zinc-50"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </span>
          ))}
          <form onSubmit={addKeyword}>
            <input
              value={newKeyword}
              onChange={(e) => setNewKeyword(e.target.value)}
              placeholder="Thêm từ khoá, Enter"
              aria-label="Thêm từ khoá"
              className="w-44 rounded-full border border-white/[0.1] bg-canvas px-3 py-1 text-xs text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
            />
          </form>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <span className={LABEL}>Đăng trong</span>
          <div className="flex gap-1.5">
            {([7, 30] as const).map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => onSave({ ...filter, days: d })}
                className={`${CHIP} ${filter.days === d ? 'border-amber-400/70 bg-amber-400/15 text-amber-200' : 'border-white/[0.1] text-zinc-300 hover:bg-white/[0.05]'}`}
              >
                {d} ngày
              </button>
            ))}
          </div>
        </div>
        <label>
          <span className={LABEL}>Lượt thích tối thiểu</span>
          <input
            type="number"
            min={0}
            step={1000}
            className={FIELD}
            value={filter.min_likes}
            onChange={(e) => onEdit({ ...filter, min_likes: Math.max(0, Number(e.target.value) || 0) })}
            onBlur={() => onSave(filter)}
          />
        </label>
        <label>
          <span className={LABEL}>Dài từ (phút)</span>
          <input
            type="number"
            min={0}
            className={FIELD}
            value={Math.round(filter.min_duration_sec / 60)}
            onChange={(e) => onEdit({ ...filter, min_duration_sec: Math.max(0, Number(e.target.value) || 0) * 60 })}
            onBlur={() => onSave(filter)}
          />
        </label>
        <label>
          <span className={LABEL}>Đến (phút, 0 = không giới hạn)</span>
          <input
            type="number"
            min={0}
            className={FIELD}
            value={Math.round(filter.max_duration_sec / 60)}
            onChange={(e) => onEdit({ ...filter, max_duration_sec: Math.max(0, Number(e.target.value) || 0) * 60 })}
            onBlur={() => onSave(filter)}
          />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => onRun(false)}
          disabled={busy}
          className="inline-flex items-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-300 disabled:opacity-50"
        >
          {scanning ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <Play className="h-4 w-4" />}
          {scanning ? 'Đang tìm…' : 'Tìm ngay'}
        </button>
        <button
          type="button"
          onClick={() => onRun(true)}
          disabled={busy}
          className="inline-flex items-center gap-2 rounded-lg border border-white/[0.12] px-4 py-2 text-sm font-medium text-zinc-100 hover:bg-white/[0.06] disabled:opacity-50"
        >
          <ShieldAlert className="h-4 w-4" />
          Tìm thủ công (xác minh Douyin)
        </button>
        {message && <p className={`text-sm ${needsVerification ? 'text-amber-300' : 'text-zinc-400'}`}>{message}</p>}
      </div>
    </section>
  )
}
