export interface RunEvent {
  stage: string
  message: string
  provider?: string
  subproject?: string
  error?: string
  at?: number
  done?: number
  total?: number
}

function asRecord(data: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(data)
    return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : null
  } catch {
    return null
  }
}

/** Parse the payload of an SSE `progress` event. Returns null on malformed data. */
export function parseEvent(data: string): RunEvent | null {
  const v = asRecord(data)
  if (!v || typeof v.stage !== 'string' || typeof v.message !== 'string') return null
  const text = (key: string) => (typeof v[key] === 'string' ? (v[key] as string) : undefined)
  const number = (key: string) => (typeof v[key] === 'number' ? (v[key] as number) : undefined)
  return {
    stage: v.stage,
    message: v.message,
    provider: text('provider'),
    subproject: text('subproject'),
    error: text('error'),
    at: number('at'),
    done: number('done'),
    total: number('total'),
  }
}

/**
 * Follow a run's events, from number `after` on. The browser reconnects by
 * itself and says which event it saw last, so nothing is lost or repeated.
 * `onEnd` is called once, when the run is no longer active.
 */
export function followRun(
  runId: string,
  after: number,
  onEvent: (event: RunEvent) => void,
  onEnd: () => void,
): () => void {
  const es = new EventSource(`/api/research/${encodeURIComponent(runId)}/events?after=${after}`)
  es.addEventListener('progress', (e) => {
    const event = parseEvent((e as MessageEvent<string>).data)
    if (event) onEvent(event)
  })
  es.addEventListener('end', () => {
    es.close()
    onEnd()
  })
  return () => es.close()
}
