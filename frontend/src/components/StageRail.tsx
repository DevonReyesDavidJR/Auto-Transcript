import type { Video } from '../api'

const STEPS = ['Tải về', 'Dịch', 'Duyệt', 'Xuất'] as const

type StepState = 'done' | 'current' | 'running' | 'failed' | 'todo'

/** Where a video is in Tải về → Dịch → Duyệt → Xuất, one state per step. */
export function stageStates(video: Pick<Video, 'status' | 'raw_path'>): StepState[] {
  switch (video.status) {
    case 'preparing':
      return ['running', 'running', 'todo', 'todo']
    case 'review_ready':
      return ['done', 'done', 'current', 'todo']
    case 'rendering':
      return ['done', 'done', 'done', 'running']
    case 'exported':
      return ['done', 'done', 'done', 'done']
    case 'error':
      // A video with its source downloaded failed while exporting; otherwise while preparing.
      return video.raw_path ? ['done', 'done', 'done', 'failed'] : ['failed', 'todo', 'todo', 'todo']
    default:
      return ['current', 'todo', 'todo', 'todo']
  }
}

const BAR: Record<StepState, string> = {
  done: 'bg-emerald-400',
  current: 'bg-amber-400',
  running: 'bg-amber-400 animate-pulse motion-reduce:animate-none',
  failed: 'bg-rose-500',
  todo: 'bg-white/[0.1]',
}

const LABEL: Record<StepState, string> = {
  done: 'text-zinc-400',
  current: 'text-amber-300 font-semibold',
  running: 'text-amber-300 font-semibold',
  failed: 'text-rose-300 font-semibold',
  todo: 'text-zinc-600',
}

export function StageRail({ video }: { video: Pick<Video, 'status' | 'raw_path'> }) {
  const states = stageStates(video)
  return (
    <ol className="grid grid-cols-4 gap-1" aria-label="Tiến độ video">
      {STEPS.map((step, i) => (
        <li key={step} className="min-w-0">
          <span className={`block h-1 rounded-full ${BAR[states[i]]}`} />
          <span className={`mt-1 block truncate text-[10.5px] leading-none ${LABEL[states[i]]}`}>
            {step}
            <span className="sr-only">
              {states[i] === 'done' ? ' (xong)' : states[i] === 'failed' ? ' (lỗi)' : states[i] === 'todo' ? '' : ' (đang ở bước này)'}
            </span>
          </span>
        </li>
      ))}
    </ol>
  )
}
