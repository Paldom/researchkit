import { useEffect, useRef } from 'react'
import type { RunEvent } from '../lib/sse'

interface Props {
  events: RunEvent[]
  running: boolean
}

const clock = (at?: number) =>
  at === undefined
    ? ''
    : new Date(at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

export default function ProgressFeed({ events, running }: Props) {
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [events])

  return (
    <div
      ref={scrollRef}
      role="log"
      aria-label="Run log"
      className="max-h-80 space-y-1 overflow-y-auto rounded-lg border border-neutral-200
        bg-neutral-50 p-3 font-mono text-xs dark:border-neutral-800 dark:bg-neutral-900"
    >
      {events.map((e, i) => (
        <div key={i} className="flex items-baseline gap-2">
          <span className="shrink-0 text-neutral-400">{clock(e.at)}</span>
          <span className="min-w-0 break-words">
            {e.subproject && (
              <span className="text-neutral-500">[{e.subproject.slice(0, 40)}…] </span>
            )}
            {e.message}
            {e.error && <span className="text-red-700 dark:text-red-400"> ({e.error})</span>}
          </span>
          {e.done !== undefined && e.total !== undefined && (
            <span className="ml-auto shrink-0 text-neutral-500">
              {e.done}/{e.total}
            </span>
          )}
        </div>
      ))}
      {running && <div className="animate-pulse text-neutral-500">working…</div>}
      {!running && events.length === 0 && <div className="text-neutral-500">Nothing logged.</div>}
    </div>
  )
}
