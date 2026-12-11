// `host.subagents`: external runs (id prefix `ext:`) in the Subagents frame of every
// open tile of a stored session. A stored session with no open tile is a no-op;
// `upsertExternal` then returns 0, so the caller keeps the run and sends it again.

import { $sessionTiles } from '@/store/session-states'
import { $subagentsBySession, upsertSubagent } from '@/store/subagents'

export interface ExternalSubagentRun {
  id: string
  goal: string
  status: 'completed' | 'failed' | 'running'
  startedAt: number
  updatedAt: number
  summary?: string
  model?: string
}

const externalRunId = (id: string) => (id.startsWith('ext:') ? id : `ext:${id}`)

const runtimeIdsForStoredSession = (storedSessionId: string): string[] =>
  $sessionTiles
    .get()
    .filter(tile => tile.storedSessionId === storedSessionId && tile.runtimeId)
    .map(tile => tile.runtimeId as string)

/** Returns the count of open tiles that got the run. 0 means not delivered: send it again later. */
function upsertExternalSubagent(storedSessionId: string, run: ExternalSubagentRun): number {
  const id = externalRunId(run.id)
  const runtimeIds = runtimeIdsForStoredSession(storedSessionId)

  for (const runtimeId of runtimeIds) {
    upsertSubagent(runtimeId, {
      goal: run.goal,
      model: run.model,
      status: run.status,
      subagent_id: id,
      summary: run.summary
    })

    const map = $subagentsBySession.get()
    const list = map[runtimeId] ?? []

    if (list.some(item => item.id === id)) {
      // upsertSubagent stamps its own clock; an external run keeps its own times.
      const next = list.map(item =>
        item.id === id ? { ...item, startedAt: run.startedAt, updatedAt: run.updatedAt } : item
      )

      $subagentsBySession.set({ ...map, [runtimeId]: next })
    }
  }

  return runtimeIds.length
}

function removeExternalSubagent(storedSessionId: string, runId: string) {
  const id = externalRunId(runId)

  for (const runtimeId of runtimeIdsForStoredSession(storedSessionId)) {
    const map = $subagentsBySession.get()
    const list = map[runtimeId]

    if (list?.some(item => item.id === id)) {
      $subagentsBySession.set({ ...map, [runtimeId]: list.filter(item => item.id !== id) })
    }
  }
}

export const subagentsHost = {
  upsertExternal: upsertExternalSubagent,
  removeExternal: removeExternalSubagent
}
