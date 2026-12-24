import { useCallback, useEffect, useState } from 'react'
import { ApiError, errorText, listRuns } from './api'

export type RunStatus =
  'running' | 'pausing' | 'paused' | 'stopping' | 'stopped' | 'done' | 'failed' | 'interrupted'

export type Step = 'plan' | 'search' | 'read' | 'write' | 'combine' | 'save'

export interface RunError {
  kind: string
  message: string
  retry_at?: number // seconds since the epoch, when the message says so
}

/** One part of a boosted run; a plain run has a single part named ''. */
export interface RunPart {
  state?: 'waiting' | 'running' | 'done' | 'failed'
  step?: Step
  done?: number
  total?: number
  error?: RunError
  failed_sources?: Record<string, RunError>
}

export interface Run {
  id: string
  topic: string
  status: RunStatus
  active: boolean
  resumable: boolean
  project: string | null
  brain: string | null
  error: RunError | null
  brain_error: string | null
  attempt: number
  created_at: number
  elapsed_s: number
  step: Step
  parts: Record<string, RunPart>
  waiting_for: string[]
  events: number
}

export type Command = 'pause' | 'stop' | 'resume'

export const STATUS_LABEL: Record<RunStatus, string> = {
  running: 'Running',
  pausing: 'Pausing',
  paused: 'Paused',
  stopping: 'Stopping',
  stopped: 'Stopped',
  done: 'Done',
  failed: 'Failed',
  interrupted: 'Interrupted',
}

export const STEP_LABEL: Record<Step, string> = {
  plan: 'Planning',
  search: 'Searching',
  read: 'Reading sources',
  write: 'Writing',
  combine: 'Combining the parts',
  save: 'Saving to the brain',
}

export function formatElapsed(seconds: number): string {
  const minutes = Math.floor(seconds / 60)
  if (minutes < 1) return 'under a minute'
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

/** The parts of a boosted run (a plain run has none to show). */
export function partsOf(run: Run): [string, RunPart][] {
  return Object.entries(run.parts).filter(([topic]) => topic !== '')
}

export function missingParts(run: Run): string[] {
  return run.active
    ? []
    : partsOf(run)
        .filter(([, part]) => part.state !== 'done')
        .map(([topic]) => topic)
}

/** Sources that gave nothing, across every part. */
export function failedSources(run: Run): [string, RunError][] {
  const seen = new Map<string, RunError>()
  for (const part of Object.values(run.parts)) {
    for (const [name, error] of Object.entries(part.failed_sources ?? {})) {
      if (!seen.has(name)) seen.set(name, error)
    }
  }
  return [...seen]
}

function partText(part: RunPart): string {
  if (part.state === 'waiting') return 'Waiting for its turn'
  if (part.step === 'search' && part.total) {
    return `Searching: ${part.done ?? 0} of ${part.total} sources`
  }
  return part.step ? STEP_LABEL[part.step] : 'Starting'
}

export function describePart(part: RunPart, active: boolean): string {
  if (part.state === 'done') return 'Finished'
  if (part.state === 'failed') return 'Failed'
  return active ? partText(part) : 'Not finished'
}

/** One line: what the run is doing, or how it ended. */
export function describeRun(run: Run): string {
  const parts = partsOf(run)
  const finished = parts.filter(([, p]) => p.state === 'done').length
  if (run.status === 'pausing') return 'Finishing the current step, then it pauses'
  if (run.status === 'stopping') return 'Ending the calls in progress'
  if (run.active) {
    if (run.step === 'plan' || run.step === 'combine' || run.step === 'save') {
      return STEP_LABEL[run.step]
    }
    if (parts.length > 0) return `${finished} of ${parts.length} parts finished`
    return partText(run.parts[''] ?? {})
  }
  const missing = missingParts(run).length
  if (run.status === 'done') {
    if (missing > 0) {
      return `Report ready, but ${missing} of ${parts.length} parts ${missing === 1 ? 'is' : 'are'} missing`
    }
    return run.brain_error ? 'Report ready, not saved to the brain' : 'Report ready'
  }
  if (run.status === 'failed') return run.error?.message ?? 'The research failed'
  if (run.status === 'interrupted') return 'The server stopped while this was running'
  return 'Finished steps are kept'
}

/** What an error means and what to do about it, in plain words. */
export function explainError(error: RunError): string {
  switch (error.kind) {
    case 'quota': {
      const until = error.retry_at
        ? ` It is back ${new Date(error.retry_at * 1000).toLocaleString([], {
            weekday: 'short',
            hour: '2-digit',
            minute: '2-digit',
          })}.`
        : ''
      return `A subscription is out of quota.${until}`
    }
    case 'rate_limit':
      return 'The service is limiting requests. Try again in a few minutes.'
    case 'auth':
      return 'A login has expired. Log in again in a terminal.'
    case 'config':
      return 'A model or setting was refused. `researchkit doctor` checks them.'
    case 'timeout':
      return 'It took too long to answer.'
    case 'transient':
      return 'The connection failed.'
    default:
      return 'Something went wrong.'
  }
}

const OLDER_SERVER = 'The server is older than this page. Restart researchkit-server.'
const BUSY_MS = 2500
const IDLE_MS = 15000

/** Every run the server knows, kept current: often while one is active. */
export function useRuns() {
  const [runs, setRuns] = useState<Run[]>([])
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async (): Promise<void> => {
    try {
      const list = await listRuns()
      setRuns(list)
      setError(null)
    } catch (e) {
      const older = e instanceof ApiError && (e.status === 404 || e.status === 405)
      setError(older ? OLDER_SERVER : errorText(e))
    }
  }, [])

  const busy = error !== null || runs.some((r) => r.active)
  useEffect(() => {
    const first = setTimeout(() => void refresh(), 0)
    const timer = setInterval(() => void refresh(), busy ? BUSY_MS : IDLE_MS)
    return () => {
      clearTimeout(first)
      clearInterval(timer)
    }
  }, [refresh, busy])

  return { runs, error, refresh }
}
