// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { createClientSessionState } from '@/lib/chat-runtime'
import * as session from '@/store/session'
import * as states from '@/store/session-states'
import * as subagents from '@/store/subagents'
import { $subagentsBySession } from '@/store/subagents'

import { type ExternalSubagentRun, host } from './index'

const STORED_ID = 'crew-stored-1'
const RUNTIME_ID = 'runtime-crew-1'
const STARTED_AT = 1_700_000_000_000
const UPDATED_AT = 1_700_000_005_000

function payload(overrides: Partial<ExternalSubagentRun> = {}): ExternalSubagentRun {
  return {
    goal: 'Crew run',
    id: 'run-1',
    startedAt: STARTED_AT,
    status: 'running',
    updatedAt: UPDATED_AT,
    ...overrides
  }
}

beforeEach(() => {
  $subagentsBySession.set({})
  window.localStorage.clear()
})

afterEach(() => {
  $subagentsBySession.set({})
  states.$sessionTiles.set([])
  session.$selectedStoredSessionId.set(null)
  session.$activeSessionId.set(null)
})

describe('host.subagents external runs', () => {
  it('upsertExternal adds one entry under the runtime id of the open tile', () => {

    states.publishSessionState(RUNTIME_ID, createClientSessionState(STORED_ID))
    states.$sessionTiles.set([{ runtimeId: RUNTIME_ID, storedSessionId: STORED_ID }])
    host.subagents.upsertExternal(STORED_ID, payload())

    const entries = subagents.$subagentsBySession.get()[RUNTIME_ID] ?? []

    expect(entries).toHaveLength(1)
    expect(entries[0].id).toBe('ext:run-1')
    expect(entries[0].goal).toBe('Crew run')
    expect(entries[0].status).toBe('running')
    expect(entries[0].startedAt).toBe(STARTED_AT)
    expect(entries[0].updatedAt).toBe(UPDATED_AT)

    host.subagents.upsertExternal(STORED_ID, payload({ id: 'ext:run-1', status: 'completed', summary: 'done' }))

    const updated = subagents.$subagentsBySession.get()[RUNTIME_ID] ?? []

    expect(updated).toHaveLength(1)
    expect(updated[0].status).toBe('completed')
    expect(updated[0].summary).toBe('done')
  })

  it('upsertExternal for a stored id with no open tile adds nothing', () => {

    host.subagents.upsertExternal('unknown-stored', payload())

    expect(Object.values(subagents.$subagentsBySession.get()).flat()).toHaveLength(0)
  })

  it('upsertExternal returns the count of tiles it updated', () => {
    expect(host.subagents.upsertExternal(STORED_ID, payload())).toBe(0)

    states.publishSessionState(RUNTIME_ID, createClientSessionState(STORED_ID))
    states.$sessionTiles.set([{ runtimeId: RUNTIME_ID, storedSessionId: STORED_ID }])

    expect(host.subagents.upsertExternal(STORED_ID, payload())).toBe(1)
  })

  it('removeExternal drops the external entry and keeps the normal events untouched', () => {

    states.publishSessionState(RUNTIME_ID, createClientSessionState(STORED_ID))
    states.$sessionTiles.set([{ runtimeId: RUNTIME_ID, storedSessionId: STORED_ID }])

    subagents.upsertSubagent(RUNTIME_ID, { goal: 'Native run', status: 'running', subagent_id: 'native-1' })

    host.subagents.upsertExternal(STORED_ID, payload())
    host.subagents.removeExternal(STORED_ID, 'run-1')

    const entries = subagents.$subagentsBySession.get()[RUNTIME_ID] ?? []

    expect(entries.map(entry => entry.id)).toEqual(['native-1'])
  })

  it('upsertExternal reaches the main chat thread with no tile', () => {
    session.$selectedStoredSessionId.set('S')
    session.$activeSessionId.set('R')

    expect(host.subagents.upsertExternal('S', payload())).toBe(1)
    expect((subagents.$subagentsBySession.get()['R'] ?? []).map(entry => entry.id)).toEqual(['ext:run-1'])

    host.subagents.removeExternal('S', 'run-1')

    expect(subagents.$subagentsBySession.get()['R'] ?? []).toHaveLength(0)
  })

  it('upsertExternal skips the main thread of a different stored session', () => {
    session.$selectedStoredSessionId.set('X')
    session.$activeSessionId.set('R')

    expect(host.subagents.upsertExternal('S', payload())).toBe(0)
    expect(Object.values(subagents.$subagentsBySession.get()).flat()).toHaveLength(0)
  })

  it('upsertExternal counts a runtime in a tile and in main only once', () => {
    states.publishSessionState(RUNTIME_ID, createClientSessionState(STORED_ID))
    states.$sessionTiles.set([{ runtimeId: RUNTIME_ID, storedSessionId: STORED_ID }])
    session.$selectedStoredSessionId.set(STORED_ID)
    session.$activeSessionId.set(RUNTIME_ID)

    expect(host.subagents.upsertExternal(STORED_ID, payload())).toBe(1)
    expect(subagents.$subagentsBySession.get()[RUNTIME_ID] ?? []).toHaveLength(1)
  })
})
