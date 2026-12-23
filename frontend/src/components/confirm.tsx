import { useEffect, useRef } from 'react'
import { createRoot } from 'react-dom/client'

// The app's own yes/no box. window.confirm() is drawn by the browser engine and opens with the page's
// address ("127.0.0.1:51234 says…"), which reads like a stranger's page asking.

const button =
  'inline-flex items-center justify-center rounded-lg border border-white/[0.12] bg-white/[0.04] px-4 py-2 text-sm font-medium text-zinc-100 transition-colors hover:bg-white/[0.08] focus-visible:outline-2 focus-visible:outline-amber-300'
const primary =
  'inline-flex items-center justify-center rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-amber-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-300'

function ConfirmBox({ message, yes, onAnswer }: { message: string; yes: string; onAnswer: (ok: boolean) => void }) {
  const ok = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    ok.current?.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onAnswer(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onAnswer])
  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/60 p-4" onClick={() => onAnswer(false)}>
      <div
        role="alertdialog"
        aria-modal="true"
        aria-describedby="confirm-message"
        className="w-full max-w-md rounded-xl border border-white/[0.1] bg-raised p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <p id="confirm-message" className="whitespace-pre-line text-sm leading-relaxed text-zinc-100">
          {message}
        </p>
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" className={button} onClick={() => onAnswer(false)}>
            Huỷ
          </button>
          <button type="button" ref={ok} className={primary} onClick={() => onAnswer(true)}>
            {yes}
          </button>
        </div>
      </div>
    </div>
  )
}

/** Ask in the app's own box: true for yes. Escape, a click outside or Huỷ is no. */
export function askConfirm(message: string, yes = 'Tiếp tục'): Promise<boolean> {
  return new Promise((resolve) => {
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    const before = document.activeElement as HTMLElement | null
    let answered = false
    const answer = (value: boolean) => {
      if (answered) return
      answered = true
      root.unmount()
      host.remove()
      before?.focus?.()
      resolve(value)
    }
    root.render(<ConfirmBox message={message} yes={yes} onAnswer={answer} />)
  })
}
