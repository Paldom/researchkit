import { useState } from 'react'
import { missingParts, type Command, type Run } from '../lib/runs'

const button =
  'rounded-lg border border-neutral-300 px-2.5 py-1 text-xs font-medium hover:bg-neutral-100 ' +
  'disabled:cursor-not-allowed disabled:opacity-50 dark:border-neutral-700 dark:hover:bg-neutral-800'
const primary = `${button} border-orange-600 bg-orange-600 text-white hover:bg-orange-500 dark:border-orange-600 dark:hover:bg-orange-500`
const danger = `${button} border-red-600 bg-red-600 text-white hover:bg-red-500 dark:border-red-600 dark:hover:bg-red-500`

interface Props {
  run: Run
  onCommand: (run: Run, command: Command) => Promise<void>
}

function resumeLabel(run: Run): string | null {
  if (run.active) return null
  const missing = missingParts(run).length
  if (run.status === 'done') {
    if (missing > 0) return missing === 1 ? 'Run the missing part' : `Run ${missing} missing parts`
    return run.brain_error ? 'Save to the brain again' : null
  }
  return 'Resume'
}

/** Pause, stop and resume, whichever apply. Only a stop loses something, so
 * only a stop asks first. */
export default function RunControls({ run, onCommand }: Props) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)

  async function send(command: Command) {
    setAsking(false)
    setBusy(true)
    await onCommand(run, command)
    setBusy(false)
  }

  const resume = resumeLabel(run)
  const stoppable = run.status === 'running' || run.status === 'pausing'

  if (asking && stoppable) {
    const calls = run.waiting_for.length
    return (
      <div role="group" aria-label="Confirm stop" className="space-y-1.5">
        <p className="text-xs text-neutral-600 dark:text-neutral-300">
          {calls > 0
            ? `${calls} ${calls === 1 ? 'call' : 'calls'} in progress will be cut and may still count against your quota. `
            : ''}
          Finished steps are kept, and you can resume.
        </p>
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className={danger} onClick={() => void send('stop')}>
            Stop now
          </button>
          {run.status === 'running' && (
            <button type="button" className={button} onClick={() => void send('pause')}>
              Pause after this step
            </button>
          )}
          <button type="button" className={button} onClick={() => setAsking(false)}>
            Keep running
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="flex shrink-0 gap-1.5">
      {run.status === 'running' && (
        <button
          type="button"
          className={button}
          disabled={busy}
          onClick={() => void send('pause')}
          title="Finish the step it is in, then hold. Nothing is lost."
        >
          Pause
        </button>
      )}
      {stoppable && (
        <button type="button" className={button} disabled={busy} onClick={() => setAsking(true)}>
          {run.status === 'pausing' ? 'Stop now' : 'Stop'}
        </button>
      )}
      {resume && (
        <button
          type="button"
          className={primary}
          disabled={busy}
          onClick={() => void send('resume')}
        >
          {resume}
        </button>
      )}
    </div>
  )
}
