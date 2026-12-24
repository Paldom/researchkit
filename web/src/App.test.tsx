import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const providers = ['openai', 'gemini', 'grok', 'perplexity', 'tavily', 'claude', 'github', 'glm']

const config = {
  active_preset: 'default',
  presets: ['default', 'optimal'],
  providers,
  default_providers: providers,
  connectors: [],
  default_sites: [],
}

const projects = [
  {
    name: 'proj_a',
    topic: 'agents everywhere',
    days: 7,
    providers: ['openai'],
    created_at: '2026-07-01T10:00:00',
    has_report: true,
  },
]

let runs: Record<string, unknown>[] = []

const run = {
  id: 'r1',
  topic: 'a long run',
  status: 'running',
  active: true,
  resumable: false,
  project: 'proj_a',
  brain: null,
  error: null,
  brain_error: null,
  attempt: 1,
  created_at: 1,
  elapsed_s: 5,
  step: 'search',
  parts: {},
  waiting_for: [],
  events: 0,
}

beforeEach(() => {
  localStorage.clear()
  window.location.hash = ''
  runs = []
  vi.stubGlobal(
    'EventSource',
    class {
      addEventListener() {}
      close() {}
    },
  )
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/api/research') && init?.method === 'POST') {
        return Response.json({ detail: '20 runs are active' }, { status: 429 })
      }
      if (url.endsWith('/api/research')) return Response.json(runs)
      if (url.endsWith('/stop')) return Response.json({ detail: 'Already over' }, { status: 409 })
      if (url.endsWith('/api/config')) return Response.json(config)
      if (url.endsWith('/api/projects')) return Response.json(projects)
      if (url.endsWith('/report')) return new Response('# Report Title')
      if (url.endsWith('/prompt')) return new Response('ARTICLE PROMPT TEXT')
      if (url.endsWith('/result')) return Response.json({ ok: true })
      if (url.includes('/links')) return Response.json({})
      if (url.endsWith('/log')) return new Response('log line')
      return new Response('not found', { status: 404 })
    }),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('App', () => {
  it('toggles the projects sidebar and remembers it in localStorage', async () => {
    render(<App />)
    expect(await screen.findByText('agents everywhere')).toBeTruthy()

    fireEvent.click(screen.getByLabelText('Toggle projects sidebar'))
    expect(screen.queryByText('Past projects')).toBeNull()
    expect(localStorage.getItem('researchkit.sidebar')).toBe('closed')

    fireEvent.click(screen.getByLabelText('Toggle projects sidebar'))
    expect(screen.getByText('Past projects')).toBeTruthy()
    expect(localStorage.getItem('researchkit.sidebar')).toBe('open')
  })

  it('opens a project and renders tab content fetched per tab', async () => {
    render(<App />)
    fireEvent.click(await screen.findByText('agents everywhere'))

    // Report tab loads by default; markdown h1 gets rendered
    expect(await screen.findByText('Report Title')).toBeTruthy()

    fireEvent.click(screen.getByRole('tab', { name: 'Prompt' }))
    expect(await screen.findByText('ARTICLE PROMPT TEXT')).toBeTruthy()
  })

  it('finds a run again after a reload, by its address', async () => {
    runs = [run]
    window.location.hash = '#/run/r1'
    render(<App />)
    expect(await screen.findByRole('region', { name: 'Run details' })).toBeTruthy()
    expect(document.title).toBe('(1) researchkit')
    // The form is not blocked: another run can start meanwhile.
    expect(screen.getByRole('button', { name: 'Start research' })).toBeTruthy()
  })

  it('shows the words of the server when it refuses', async () => {
    runs = [run]
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }))
    fireEvent.click(screen.getByRole('button', { name: 'Stop now' }))
    expect(await screen.findByText('Already over')).toBeTruthy()

    fireEvent.change(await screen.findByLabelText('Topic'), { target: { value: 'something' } })
    fireEvent.submit(screen.getByRole('button', { name: 'Start research' }))
    expect(await screen.findByText('Not started: 20 runs are active')).toBeTruthy()
  })

  it('offers to finish a project that stopped half-way', async () => {
    const original = projects[0]
    projects[0] = { ...original, resumable: true, missing_parts: 2 } as typeof original
    render(<App />)
    fireEvent.click(await screen.findByText('agents everywhere'))
    expect(await screen.findByText(/2 of its parts have no result/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Continue' })).toBeTruthy()
    projects[0] = original
  })

  it('says so when the server still runs the version before this page', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).endsWith('/api/research')
          ? new Response('{}', { status: 405 })
          : Response.json(String(input).endsWith('/api/config') ? config : []),
      ),
    )
    render(<App />)
    expect((await screen.findByRole('alert')).textContent).toContain('Restart researchkit-server')
  })

  it('says so when the server is gone', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    render(<App />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Is researchkit-server running?'),
    )
  })
})
