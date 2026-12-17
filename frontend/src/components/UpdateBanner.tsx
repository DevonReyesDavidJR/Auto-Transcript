import { useCallback, useEffect, useState } from 'react'
import { Download } from 'lucide-react'
import { api, RELEASES_URL } from '../api'
import type { UpdateStatus } from '../api'

const IDLE_POLL_MS = 30 * 60 * 1000
const BUSY_POLL_MS = 2000
const BUSY = new Set(['downloading', 'waiting', 'installing'])
const LOCKED = new Set(['waiting', 'installing'])

function headline(status: UpdateStatus): string {
  const pct = Math.round(status.progress * 100)
  if (status.state === 'downloading') return `Đang tải bản ${status.latest}… ${pct}%`
  if (status.state === 'ready') return `Bản ${status.latest} đã tải xong`
  if (status.state === 'waiting') return `Bản ${status.latest} sẽ được cài khi việc đang chạy xong`
  if (status.state === 'installing') return 'Đang khởi động lại để cập nhật…'
  return `Có bản mới ${status.latest}`
}

function buttonText(status: UpdateStatus): string {
  if (status.state === 'downloading') return status.install_requested ? 'Sẽ khởi động lại khi tải xong' : 'Khởi động lại khi tải xong'
  if (status.state === 'waiting') return 'Đang chờ…'
  if (status.state === 'installing') return 'Đang khởi động lại…'
  if (status.state === 'error') return 'Thử lại'
  return 'Khởi động lại'
}

export function UpdateBanner() {
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  const [showNotes, setShowNotes] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    try {
      setStatus(await api.getUpdate())
    } catch {
      // No banner when the check itself fails; Settings shows why.
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const busy = status ? BUSY.has(status.state) : false
  useEffect(() => {
    const timer = window.setInterval(() => void load(), busy ? BUSY_POLL_MS : IDLE_POLL_MS)
    return () => window.clearInterval(timer)
  }, [busy, load])

  if (!status?.newer) return null

  async function start() {
    setError('')
    try {
      setStatus(await api.startUpdate())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không bắt đầu cập nhật được.')
    }
  }

  return (
    <div role="status" className="border-b border-amber-400/30 bg-amber-950/60">
      <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-3 px-4 py-2.5 sm:px-6 lg:px-8">
        <Download className="h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
        <p className="text-sm font-medium text-amber-50">{headline(status)}</p>
        {status.notes && (
          <button
            type="button"
            onClick={() => setShowNotes((v) => !v)}
            aria-expanded={showNotes}
            className="text-sm text-amber-200 underline underline-offset-2 hover:text-amber-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400"
          >
            Xem thay đổi
          </button>
        )}
        <div className="ml-auto flex items-center gap-3">
          {status.state === 'error' && <span className="text-sm text-red-200">{status.message}</span>}
          {error && <span className="text-sm text-red-200">{error}</span>}
          {status.can_install ? (
            <button
              type="button"
              onClick={start}
              disabled={LOCKED.has(status.state) || status.install_requested}
              className="rounded-lg bg-amber-400 px-3 py-1.5 text-sm font-semibold text-zinc-950 hover:bg-amber-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-200 disabled:cursor-default disabled:bg-amber-400/70"
            >
              {buttonText(status)}
            </button>
          ) : (
            <a
              href={RELEASES_URL}
              target="_blank"
              rel="noreferrer"
              className="text-sm font-semibold text-amber-100 underline underline-offset-2"
            >
              Tải bản mới trên trang GitHub
            </a>
          )}
        </div>
        {showNotes && (
          <pre className="w-full whitespace-pre-wrap rounded-lg bg-black/30 p-3 font-sans text-sm text-amber-50/90">
            {status.notes}
          </pre>
        )}
      </div>
    </div>
  )
}
