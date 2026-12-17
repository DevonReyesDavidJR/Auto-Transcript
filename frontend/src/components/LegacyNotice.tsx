import { useEffect, useState } from 'react'
import { HardDrive } from 'lucide-react'
import { api } from '../api'

export function LegacyNotice({ onOpen }: { onOpen: () => void }) {
  const [total, setTotal] = useState(0)

  useEffect(() => {
    api
      .listLegacy()
      .then((list) => setTotal(list.reduce((sum, l) => sum + l.size_bytes, 0)))
      .catch(() => setTotal(0))
  }, [])

  if (total === 0) return null

  return (
    <div className="border-b border-white/[0.08] bg-white/[0.03]">
      <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-3 px-4 py-2 sm:px-6 lg:px-8">
        <HardDrive className="h-4 w-4 shrink-0 text-zinc-400" aria-hidden="true" />
        <p className="text-sm text-zinc-300">
          Bản cũ còn để lại {(total / 1024 ** 3).toFixed(1)} GB video, thư viện và mô hình trên ổ đĩa.
        </p>
        <button
          type="button"
          onClick={onOpen}
          className="ml-auto text-sm font-medium text-amber-300 underline underline-offset-2 hover:text-amber-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400"
        >
          Xem và xoá
        </button>
      </div>
    </div>
  )
}
