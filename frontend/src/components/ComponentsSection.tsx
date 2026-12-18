import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Download, Loader2, RefreshCw } from 'lucide-react'
import { api } from '../api'
import type { MachineComponent } from '../api'

const BUSY_POLL_MS = 2000

/** Models and tools on this machine: what the current settings need, what is missing, and a way to fetch it. */
export function ComponentsSection() {
  const [rows, setRows] = useState<MachineComponent[] | null>(null)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)

  const load = useCallback(async () => {
    setChecking(true)
    try {
      setRows(await api.listComponents())
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không kiểm tra được.')
    } finally {
      setChecking(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const busy = rows?.some((r) => r.state === 'downloading') ?? false
  useEffect(() => {
    if (!busy) return
    const timer = window.setInterval(() => void load(), BUSY_POLL_MS)
    return () => window.clearInterval(timer)
  }, [busy, load])

  async function download(keys?: string[]) {
    setError('')
    try {
      setRows((await api.downloadComponents(keys)).components)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không bắt đầu tải được.')
    }
  }

  const required = rows?.filter((r) => r.required) ?? []
  const optional = rows?.filter((r) => !r.required) ?? []
  const missing = required.filter((r) => !r.installed && r.can_download && r.state !== 'downloading')

  return (
    <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-zinc-100">Thành phần trên máy</h2>
          <p className="mt-1 max-w-[68ch] text-[13px] text-zinc-400">
            Mô hình AI và công cụ app cần. Phần cần dùng theo cài đặt hiện tại nằm ở trên; tải trước phần tùy chọn để khỏi
            chờ khi đổi mô hình.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void load()}
            disabled={checking}
            className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] px-3 py-1.5 text-[13px] text-zinc-200 hover:bg-white/[0.06] disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${checking ? 'animate-spin' : ''}`} aria-hidden="true" />
            Kiểm tra lại
          </button>
          {missing.length > 0 && (
            <button
              type="button"
              onClick={() => void download()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-400 px-3 py-1.5 text-[13px] font-semibold text-zinc-950 hover:bg-amber-300"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Tải {missing.length} phần còn thiếu
            </button>
          )}
        </div>
      </div>

      {error && (
        <p role="alert" className="flex items-start gap-2 text-[13px] text-rose-300">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          {error}
        </p>
      )}

      {rows === null ? (
        <p className="flex items-center gap-2 text-[13px] text-zinc-400">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> Đang kiểm tra…
        </p>
      ) : (
        <>
          {required.length > 0 && missing.length === 0 && !busy && required.every((r) => r.installed) && (
            <p className="flex items-center gap-2 text-[13px] text-emerald-300">
              <CheckCircle2 className="h-4 w-4" aria-hidden="true" /> Đủ mọi thứ cài đặt hiện tại cần.
            </p>
          )}
          <ComponentList title="Cần dùng" rows={required} onDownload={download} />
          {optional.length > 0 && <ComponentList title="Tùy chọn" rows={optional} onDownload={download} />}
        </>
      )}
    </section>
  )
}

function ComponentList({
  title,
  rows,
  onDownload,
}: {
  title: string
  rows: MachineComponent[]
  onDownload: (keys: string[]) => void
}) {
  return (
    <div>
      <p className="mb-1.5 text-[12px] font-medium text-zinc-500">{title}</p>
      <ul className="divide-y divide-white/[0.06] rounded-lg border border-white/[0.06]">
        {rows.map((r) => (
          <li key={r.key} className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-3.5 py-2.5">
            <Status row={r} />
            <div className="min-w-0 flex-1">
              <p className="text-[13px] font-medium text-zinc-100">
                {r.label}
                {r.size && <span className="ml-2 font-normal text-zinc-500">{r.size}</span>}
              </p>
              <p className="text-[12px] text-zinc-500">{r.detail}</p>
              {r.state === 'error' && <p className="mt-0.5 break-words text-[12px] text-rose-300">Lỗi: {r.message}</p>}
            </div>
            {r.state === 'downloading' ? (
              <span className="inline-flex items-center gap-1.5 text-[12px] text-amber-200">
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                {r.message || 'Đang tải…'}
              </span>
            ) : !r.installed && r.can_download ? (
              <button
                type="button"
                onClick={() => onDownload([r.key])}
                className="inline-flex items-center gap-1.5 rounded-md border border-white/[0.12] px-2.5 py-1 text-[12px] font-medium text-zinc-100 hover:border-amber-400/60 hover:text-amber-200"
              >
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                {r.state === 'error' ? 'Thử lại' : 'Tải về'}
              </button>
            ) : !r.installed ? (
              <span className="text-[12px] text-zinc-500">Cài lại app để có lại</span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  )
}

function Status({ row }: { row: MachineComponent }) {
  if (row.installed) {
    return (
      <span className="inline-flex w-[84px] items-center gap-1.5 text-[12px] text-emerald-300">
        <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" /> Đã có
      </span>
    )
  }
  return (
    <span
      className={`inline-flex w-[84px] items-center gap-1.5 text-[12px] ${row.required ? 'text-amber-300' : 'text-zinc-500'}`}
    >
      <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${row.required ? 'bg-amber-400' : 'bg-zinc-600'}`} />
      Chưa có
    </span>
  )
}
