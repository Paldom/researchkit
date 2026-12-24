import { describe, expect, it } from 'vitest'
import { parseEvent } from './sse'

describe('parseEvent', () => {
  it('parses a full payload', () => {
    const event = {
      stage: 'provider_done',
      message: 'openai: failed',
      provider: 'openai',
      subproject: 'part one',
      error: 'quota reached',
      at: 1.5,
      done: 2,
      total: 4,
    }
    expect(parseEvent(JSON.stringify(event))).toEqual(event)
  })

  it('drops wrongly-typed optionals', () => {
    const data = JSON.stringify({ stage: 'search', message: 'querying', done: 'nope' })
    expect(parseEvent(data)?.done).toBeUndefined()
  })

  it('returns null for missing required fields and for non-objects', () => {
    expect(parseEvent(JSON.stringify({ stage: 'x' }))).toBeNull()
    expect(parseEvent(JSON.stringify({ message: 'x' }))).toBeNull()
    expect(parseEvent('not json')).toBeNull()
    expect(parseEvent('null')).toBeNull()
  })
})
