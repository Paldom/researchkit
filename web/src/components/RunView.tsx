import { useEffect, useRef, useState } from 'react'
import {
  describePart,
  describeRun,
  explainError,
  failedSources,
  formatElapsed,
  partsOf,
  type Command,
  type Run,
  type RunError,
  type Step,
} from '../lib/runs'
import { followRun, type RunEvent } from '../lib/sse'
import ProgressFeed from './ProgressFeed'
import RunControls from './RunControls'
import { StatusBadge } from './RunList'

interface Props {
  run: Run
  onCommand: (run: Run, command: Command) => Promise<void>
  onOpenProject: (name: string) => void
  onForget: (run: Run) => void
  onEnd: () => void
}

const PLAIN_STEPS: [Step, string][] = [
  ['search', 'Search'],
  ['read', 'Read'],
  ['write', 'Write'],
]
const BOOSTED_STEPS: [Step, string][] = [
  ['plan', 'Plan'],
  ['search', 'Research the parts'],
  ['combine', 'Combine'],
]

function Steps({ run }: { run: Run }) {
  const steps = partsOf(run).length > 0 || run.step === 'plan' ? BOOSTED_STEPS : PLAIN_STEPS
  const at = run.status === 'done' ? steps.length : steps.findIndex(([step]) => step === run.step)
  return (
    <ol className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
      {steps.map(([step, label], i) => (
        <li
          key={step}
          aria-current={i === at ? 'step' : undefined}
          className={
            i === at
              ? 'font-semibold text-orange-700 dark:text-orange-400'
              : i < at
                ? 'text-neutral-700 dark:text-neutral-300'
                : 'text-neutral-400'
          }
        >
          {i < at ? '✓' : `${i + 1}.`} {label}
        </li>
      ))}
    </ol>
  )
}

function ErrorBox({ title, error }: { title: string; error: RunError }) {
  return (
    <div
      role="alert"
      className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800
        dark:border-red-900 dark:bg-red-950 dark:text-red-300"
    >
      <p className="font-medium">
        {title} {explainError(error)}
      </p>
      <p className="mt-1 break-words font-mono text-xs">{error.message}</p>
    </div>
  )
}

/** One run: where it is, what went wrong, and what can be done about it. */
export default function RunView({ run, onCommand, onOpenProject, onForget, onEnd }: Props) {
  const [events, setEvents] = useState<RunEvent[]>([])
  const seen = useRef(0)
  const ended = useRef(onEnd)
  useEffect(() => {
    ended.current = onEnd
  }, [onEnd])

  // A resumed run is a new attempt with the same log: go on where it was left.
  useEffect(
    () =>
      followRun(
        run.id,
        seen.current,
        (event) => {
          seen.current += 1
          setEvents((prev) => [...prev, event])
        },
        () => ended.current(),
      ),
    [run.id, run.attempt],
  )

  const parts = partsOf(run)
  const failed = failedSources(run)
  const hasReport = run.status === 'done' && run.project !== null

  return (
    <section aria-label="Run details" className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-72">
          <h2 className="text-lg font-semibold">{run.topic}</h2>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-neutral-500">
            <StatusBadge status={run.status} />
            <span>
              {run.status === 'failed' ? 'Finished steps are kept' : describeRun(run)} ·{' '}
              {formatElapsed(run.elapsed_s)} · {run.brain ? `brain: ${run.brain}` : 'no brain'}
            </span>
          </p>
        </div>
        <div className="flex flex-wrap items-start gap-1.5">
          <RunControls run={run} onCommand={onCommand} />
          {hasReport && (
            <button
              type="button"
              onClick={() => onOpenProject(run.project ?? '')}
              className="rounded-lg bg-orange-600 px-2.5 py-1 text-xs font-medium text-white
                hover:bg-orange-500"
            >
              Open report
            </button>
          )}
          {!run.active && (
            <button
              type="button"
              onClick={() => onForget(run)}
              title="Take it off this list. The research itself stays."
              className="rounded-lg px-2.5 py-1 text-xs text-neutral-500 hover:text-neutral-900
                dark:hover:text-neutral-100"
            >
              Remove from list
            </button>
          )}
        </div>
      </div>

      <Steps run={run} />

      {(run.status === 'pausing' || run.status === 'stopping') && run.waiting_for.length > 0 && (
        <p className="text-sm text-neutral-600 dark:text-neutral-300">
          Waiting for {run.waiting_for.join(', ')}.
        </p>
      )}

      {run.error && <ErrorBox title="The research stopped." error={run.error} />}
      {run.brain_error && (
        <p
          role="alert"
          className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900
            dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200"
        >
          {run.brain_error}
        </p>
      )}

      {parts.length > 0 && (
        <ul aria-label="Parts" className="space-y-2">
          {parts.map(([topic, part]) => (
            <li
              key={topic}
              className="rounded-lg border border-neutral-200 p-3 text-sm dark:border-neutral-800"
            >
              <p>{topic}</p>
              <p
                className={`mt-0.5 text-xs ${
                  part.state === 'failed' ? 'text-red-700 dark:text-red-400' : 'text-neutral-500'
                }`}
              >
                {describePart(part, run.active)}
                {part.error && `: ${explainError(part.error)} ${part.error.message}`}
              </p>
            </li>
          ))}
        </ul>
      )}

      {failed.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-neutral-600 dark:text-neutral-300">
            {failed.length === 1 ? '1 source' : `${failed.length} sources`} gave no answer; the
            research goes on without {failed.length === 1 ? 'it' : 'them'}
          </summary>
          <ul className="mt-2 space-y-1.5">
            {failed.map(([name, error]) => (
              <li key={name}>
                <span className="font-medium">{name}</span>: {explainError(error)}
                <span className="block break-words font-mono text-xs text-neutral-500">
                  {error.message}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}

      <details open={run.active} className="text-sm">
        <summary className="cursor-pointer text-neutral-600 dark:text-neutral-300">Log</summary>
        <div className="mt-2">
          <ProgressFeed events={events} running={run.active} />
        </div>
      </details>
    </section>
  )
}
