import {
  describeRun,
  formatElapsed,
  STATUS_LABEL,
  type Command,
  type Run,
  type RunStatus,
} from '../lib/runs'
import RunControls from './RunControls'

const BADGE: Record<RunStatus, string> = {
  running: 'bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-300',
  pausing: 'bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-300',
  stopping: 'bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-300',
  paused: 'bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-300',
  stopped: 'bg-neutral-200 text-neutral-700 dark:bg-neutral-800 dark:text-neutral-300',
  interrupted: 'bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-300',
  failed: 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300',
  done: 'bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300',
}

export function StatusBadge({ status }: { status: RunStatus }) {
  return (
    <span className={`shrink-0 rounded px-1.5 py-0.5 text-xs font-medium ${BADGE[status]}`}>
      {STATUS_LABEL[status]}
    </span>
  )
}

interface Props {
  runs: Run[]
  selected: string | null
  onSelect: (id: string) => void
  onCommand: (run: Run, command: Command) => Promise<void>
}

const RECENT = 5

/** Active runs, those that wait for a decision, and the last few finished. */
export default function RunList({ runs, selected, onSelect, onCommand }: Props) {
  const open = runs.filter((r) => r.active || r.resumable)
  const recent = runs.filter((r) => !r.active && !r.resumable).slice(0, RECENT)
  const shown = [...open, ...recent]
  if (shown.length === 0) return null
  return (
    <section aria-label="Runs">
      <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-neutral-500">Runs</h2>
      <ul className="divide-y divide-neutral-200 dark:divide-neutral-800">
        {shown.map((run) => (
          <li
            key={run.id}
            className={`flex flex-wrap items-center gap-x-3 gap-y-2 px-2 py-2.5 ${
              run.id === selected ? 'rounded-lg bg-orange-50 dark:bg-orange-950/40' : ''
            }`}
          >
            <button
              type="button"
              onClick={() => onSelect(run.id)}
              aria-current={run.id === selected || undefined}
              className="min-w-0 flex-1 basis-64 text-left"
            >
              <span className="flex items-center gap-2">
                <StatusBadge status={run.status} />
                <span className="truncate text-sm font-medium" title={run.topic}>
                  {run.topic}
                </span>
              </span>
              <span className="mt-0.5 block truncate text-xs text-neutral-500">
                {describeRun(run)} · {formatElapsed(run.elapsed_s)}
                {run.brain ? ` · brain: ${run.brain}` : ' · no brain'}
              </span>
            </button>
            <RunControls run={run} onCommand={onCommand} />
          </li>
        ))}
      </ul>
    </section>
  )
}
