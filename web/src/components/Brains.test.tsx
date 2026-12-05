import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AddToBrain, BrainList } from './Brains'

const brains = [{ name: 'team', path: '/b/team', notes: 12, runs: 3 }]

function mockFetch(status = 200) {
  const fetchMock = vi.fn(() => Promise.resolve(new Response('{}', { status })))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('BrainList', () => {
  it('lists brains with counts and creates a new one', async () => {
    const fetchMock = mockFetch()
    const onSelect = vi.fn()
    const onChanged = vi.fn()
    render(<BrainList brains={brains} selected={null} onSelect={onSelect} onChanged={onChanged} />)

    fireEvent.click(screen.getByRole('button', { name: /team/ }))
    expect(onSelect).toHaveBeenCalledWith('team')
    expect(screen.getByText('3 runs · 12 notes')).toBeTruthy()

    const create = screen.getByRole('button', { name: 'Create' })
    fireEvent.change(screen.getByLabelText('New brain name'), { target: { value: 'Bad!' } })
    expect(create).toHaveProperty('disabled', true)
    fireEvent.change(screen.getByLabelText('New brain name'), { target: { value: 'notes-2' } })
    fireEvent.click(create)

    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/brains',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ name: 'notes-2' }),
      }),
    )
  })
})

describe('AddToBrain', () => {
  it('ingests the project into the named brain', async () => {
    const fetchMock = mockFetch()
    const onAdded = vi.fn()
    render(<AddToBrain project="run-1" brains={brains} onAdded={onAdded} />)

    fireEvent.change(screen.getByLabelText('Save to brain'), { target: { value: 'team' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText('Saved to team.')).toBeTruthy()
    expect(onAdded).toHaveBeenCalled()
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/brains/team/ingest',
      expect.objectContaining({
        body: JSON.stringify({ projects: ['run-1'] }),
      }),
    )
  })

  it('reports a failed ingest', async () => {
    mockFetch(409)
    render(<AddToBrain project="run-1" brains={brains} onAdded={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Save to brain'), { target: { value: 'team' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Could not add/)).toBeTruthy()
  })

  it('says so when the run was only queued for the machine that owns the brain', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify([{ project: 'run-1', queued: true }]))),
    )
    render(<AddToBrain project="run-1" brains={brains} onAdded={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('Save to brain'), { target: { value: 'team' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Queued for team/)).toBeTruthy()
  })

  it('creates a new brain and saves the project into it in one step', async () => {
    const fetchMock = mockFetch()
    const onAdded = vi.fn()
    render(<AddToBrain project="run-1" brains={brains} onAdded={onAdded} />)
    const select = screen.getByLabelText('Save to brain') as HTMLSelectElement
    fireEvent.change(select, { target: { value: select.options[select.options.length - 1].value } })
    const save = screen.getByRole('button', { name: 'Save' })
    fireEvent.change(screen.getByLabelText('New brain name'), { target: { value: 'Bad!' } })
    expect(save).toHaveProperty('disabled', true)
    fireEvent.change(screen.getByLabelText('New brain name'), { target: { value: 'fresh' } })
    fireEvent.click(save)

    expect(await screen.findByText('Saved to fresh.')).toBeTruthy()
    expect(fetchMock.mock.calls.map((c) => (c as unknown[])[0])).toEqual([
      '/api/brains',
      '/api/brains/fresh/ingest',
    ])
    expect(onAdded).toHaveBeenCalled()
  })
})
