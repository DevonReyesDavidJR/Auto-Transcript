import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link2, Loader2, Plus } from 'lucide-react'

/** A paste box for one Douyin video link; onAdd throws to show its error under the box. */
export function LinkBox({ label, hint, onAdd }: { label: string; hint: string; onAdd: (url: string) => Promise<void> }) {
  const [text, setText] = useState('')
  const [adding, setAdding] = useState(false)
  const [error, setError] = useState('')

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!text.trim() || adding) return
    setAdding(true)
    setError('')
    try {
      await onAdd(text.trim())
      setText('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không lấy được video từ link này.')
    } finally {
      setAdding(false)
    }
  }

  return (
    <form onSubmit={submit} className="rounded-xl border border-white/[0.08] bg-panel p-4">
      <label htmlFor="link-box" className="mb-1.5 block text-xs font-medium text-zinc-300">
        {label}
      </label>
      <div className="flex gap-2">
        <div className="relative min-w-0 flex-1">
          <Link2 className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-500" aria-hidden="true" />
          <input
            id="link-box"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="https://v.douyin.com/… hoặc cả đoạn chia sẻ"
            className="w-full rounded-lg border border-white/[0.1] bg-canvas py-2 pl-9 pr-3 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
          />
        </div>
        <button
          type="submit"
          disabled={!text.trim() || adding}
          className="inline-flex items-center gap-2 rounded-lg border border-white/[0.12] px-4 py-2 text-sm font-medium text-zinc-100 hover:bg-white/[0.06] disabled:opacity-40"
        >
          {adding ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <Plus className="h-4 w-4" />}
          {adding ? 'Đang lấy…' : 'Thêm'}
        </button>
      </div>
      {error ? (
        <p role="alert" className="mt-2 text-[12.5px] text-rose-300">{error}</p>
      ) : (
        <p className="mt-2 text-[12px] text-zinc-500">{hint}</p>
      )}
    </form>
  )
}
