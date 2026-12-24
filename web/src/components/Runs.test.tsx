import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Run } from '../lib/runs'
import { describeRun, explainError } from '../lib/runs'
import RunList from './RunList'
import RunView from './RunView'

const base: Run = {
  id: 'r1',
  topic: 'AI agents',
  status: 'running',
  active: true,
  resumable: false,
  project: 'p1',
  brain: 'acme',
  error: null,
  brain_error: null,
  attempt: 1,
  created_at: 1,
  elapsed_s: 65 * 60,
  step: 'search',
  parts: { '': { state: 'running', step: 'search', done: 3, total: 16 } },
  waiting_for: ['claude', 'codex'],
  events: 0,
}
const ended = { active: false, waiting_for: [] }
const noop = () => undefined

class FakeEventSource {
  static all: FakeEventSource[] = []
  handlers: Record<string, (e: MessageEvent<string>) => void> = {}
  closed = false
  constructor(public url: string) {
    FakeEventSource.all.push(this)
  }
  addEventListener(name: string, handler: (e: MessageEvent<string>) => void) {
    this.handlers[name] = handler
  }
  close() {
    this.closed = true
  }
  send(name: string, data: unknown) {
    this.handlers[name](new MessageEvent(name, { data: JSON.stringify(data) }))
  }
}

beforeEach(() => {
  FakeEventSource.all = []
  vi.stubGlobal('EventSource', FakeEventSource)
})
afterEach(() => vi.unstubAllGlobals())

function list(run: Run, onCommand = vi.fn().mockResolvedValue(undefined)) {
  render(<RunList runs={[run]} selected={null} onSelect={noop} onCommand={onCommand} />)
  return onCommand
}

describe('RunList', () => {
  it('says what a run is doing and pauses it at once', () => {
    const onCommand = list(base)
    expect(screen.getByText(/Searching: 3 of 16 sources · 1 h 5 min · brain: acme/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }))
    expect(onCommand).toHaveBeenCalledExactlyOnceWith(base, 'pause')
  })

  it('asks before a stop, naming what is lost and the way that loses nothing', async () => {
    const onCommand = list(base)
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(onCommand).not.toHaveBeenCalled()
    const question = screen.getByRole('group', { name: 'Confirm stop' })
    expect(question.textContent).toContain('2 calls in progress will be cut')
    fireEvent.click(within(question).getByRole('button', { name: 'Keep running' }))
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    fireEvent.click(screen.getByRole('button', { name: 'Pause after this step' }))
    const stop = screen.getByRole('button', { name: 'Stop' })
    await waitFor(() => expect(stop).toHaveProperty('disabled', false))
    fireEvent.click(stop)
    fireEvent.click(screen.getByRole('button', { name: 'Stop now' }))
    expect(onCommand.mock.calls.map(([, command]) => command)).toEqual(['pause', 'stop'])
  })

  it.each(['paused', 'stopped', 'failed', 'interrupted'] as const)('resumes a %s run', (status) => {
    const run = { ...base, ...ended, status, resumable: true }
    const onCommand = list(run)
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    expect(onCommand).toHaveBeenCalledExactlyOnceWith(run, 'resume')
  })

  it('does not call a report with missing parts finished', () => {
    const parts = {
      one: { state: 'done' as const },
      two: { state: 'failed' as const, error: { kind: 'error', message: 'no slot' } },
    }
    list({ ...base, ...ended, status: 'done', parts })
    expect(screen.getByText(/Report ready, but 1 of 2 parts is missing/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Run the missing part' })).toBeTruthy()
  })
})

describe('RunView', () => {
  function view(run: Run) {
    const onEnd = vi.fn()
    const node = (r: Run) => (
      <RunView
        run={r}
        onCommand={vi.fn().mockResolvedValue(undefined)}
        onOpenProject={noop}
        onForget={noop}
        onEnd={onEnd}
      />
    )
    return { onEnd, node, ...render(node(run)) }
  }

  it('follows the log, and goes on from where it was after a resume', async () => {
    const { onEnd, node, rerender } = view(base)
    const [first] = FakeEventSource.all
    expect(first.url).toBe('/api/research/r1/events?after=0')
    first.send('progress', { stage: 'provider_done', message: 'grok: success' })
    expect(await screen.findByText('grok: success')).toBeTruthy()
    first.send('end', {})
    expect(first.closed && onEnd.mock.calls.length === 1).toBe(true)

    rerender(node({ ...base, attempt: 2 }))
    await waitFor(() => expect(FakeEventSource.all).toHaveLength(2))
    expect(FakeEventSource.all[1].url).toBe('/api/research/r1/events?after=1')
    expect(screen.getByText('grok: success')).toBeTruthy()
  })

  it('explains a failure and which sources gave nothing', () => {
    const quota = { kind: 'quota', message: 'Individual quota reached', retry_at: 1_798_100_000 }
    view({
      ...base,
      ...ended,
      status: 'failed',
      resumable: true,
      error: { kind: 'auth', message: 'Not logged in' },
      parts: { one: { state: 'failed', failed_sources: { gemini: quota } } },
    })
    expect(screen.getByRole('alert').textContent).toContain('A login has expired')
    expect(screen.getByText(/1 source gave no answer/)).toBeTruthy()
    expect(screen.getByText('gemini').parentElement?.textContent).toContain('It is back')
  })
})

describe('words', () => {
  it('describes the states a person has to understand', () => {
    expect(describeRun({ ...base, status: 'pausing' })).toContain('then it pauses')
    expect(describeRun({ ...base, parts: { '': { state: 'waiting' } } })).toBe(
      'Waiting for its turn',
    )
    expect(describeRun({ ...base, ...ended, status: 'interrupted' })).toContain('server stopped')
    expect(explainError({ kind: 'quota', message: '' })).toBe('A subscription is out of quota.')
  })
})
