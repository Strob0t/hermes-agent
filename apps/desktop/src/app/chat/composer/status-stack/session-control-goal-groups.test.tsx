import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type * as SessionControlModule from '@/store/session-control'

const { mockRefreshSessionControl } = vi.hoisted(() => ({ mockRefreshSessionControl: vi.fn() }))

vi.mock('@/store/session-control', async importOriginal => {
  const actual = await importOriginal<typeof SessionControlModule>()

  return { ...actual, refreshSessionControl: mockRefreshSessionControl }
})

import { I18nProvider } from '@/i18n'
import { $goalsBySession } from '@/store/goals'
import {
  $sessionControlBySession,
  type SessionControlGoal,
  type SessionControlSubgoalItem
} from '@/store/session-control'
import { $sessionStates } from '@/store/session-states'
import { $todosBySession } from '@/store/todos'

import { ComposerStatusStack } from './index'

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('ResizeObserver', ResizeObserverStub)

const SID = 'sess-groups-1'

const item = (
  id: string,
  status: SessionControlSubgoalItem['status'],
  text: string,
  extra: Partial<SessionControlSubgoalItem> = {}
): SessionControlSubgoalItem => ({ check: '', decision: null, id, status, text, ...extra })

const ITEMS: SessionControlSubgoalItem[] = [
  item('f1', 'done', 'Done criterion', { check: 'check of f1' }),
  item('f2', 'open', 'Open criterion', { check: 'check of f2' }),
  item('f4', 'waiting', 'Waiting criterion', { check: 'check of f4' }),
  item('s6c', 'owner', 'Owner criterion', {
    check: 'check of s6c',
    decision: { options: ['A: fix all', 'B: fix some'], question: 'How to continue?', recommendation: 'A' }
  }),
  item('f3', 'blocked', 'Blocked criterion', { check: 'check of f3' })
]

const goal = (): SessionControlGoal => ({
  contract: { boundaries: 'b', constraints: 'c', outcome: 'o', stop_when: 's', verification: 'v' },
  gates: [],
  max_turns: 20,
  status: 'active',
  subgoal_items: ITEMS,
  subgoals: ITEMS.map(i => i.text),
  title: 'Grouped goal',
  turns_used: 3
})

function renderOpenGoal() {
  $sessionControlBySession.set({
    [SID]: {
      capability: 'supported',
      error: null,
      loading: false,
      pendingAction: null,
      snapshot: { goal: goal(), heartbeat: null, loop: null, revision: 'r1', updated_at: 1700000000 }
    }
  })

  render(
    <MemoryRouter initialEntries={['/settings']}>
      <I18nProvider configClient={null} initialLocale="de">
        <ComposerStatusStack queue={null} sessionId={SID} />
      </I18nProvider>
    </MemoryRouter>
  )

  fireEvent.click(screen.getByRole('button', { name: /Ziel aktiv/ }))
}

describe('goal subgoal groups', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    $goalsBySession.set({})
    $sessionControlBySession.set({})
    $sessionStates.set({})
    $todosBySession.set({})
    mockRefreshSessionControl.mockResolvedValue(undefined)
  })

  afterEach(() => {
    cleanup()
    $sessionControlBySession.set({})
  })

  it('renders owner, open and done groups in that order', () => {
    renderOpenGoal()

    const owner = screen.getByText(/Wartet auf dich/)
    const open = screen.getByText(/^Offen/)
    const done = screen.getByText(/^Erledigt/)

    expect(owner.compareDocumentPosition(open) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(open.compareDocumentPosition(done) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    const ownerRow = screen.getByText('Owner criterion')
    const blockedRow = screen.getByText('Blocked criterion')
    const openRow = screen.getByText('Open criterion')

    expect(owner.compareDocumentPosition(ownerRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(ownerRow.compareDocumentPosition(blockedRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(blockedRow.compareDocumentPosition(open) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(open.compareDocumentPosition(openRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(openRow.compareDocumentPosition(done) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('done group is collapsed', () => {
    renderOpenGoal()

    expect(screen.queryByText('Done criterion')).toBeNull()
    fireEvent.click(screen.getByText(/^Erledigt/))
    expect(screen.getByText('Done criterion')).toBeTruthy()
  })

  it('click shows check and decision', () => {
    renderOpenGoal()

    expect(screen.queryByText('check of s6c')).toBeNull()
    fireEvent.click(screen.getByText('Owner criterion'))

    expect(screen.getByText('Prüfung')).toBeTruthy()
    expect(screen.getByText('check of s6c')).toBeTruthy()
    expect(screen.getByText('Entscheidung')).toBeTruthy()
    expect(screen.getByText('How to continue?')).toBeTruthy()
    expect(screen.getByText('A: fix all')).toBeTruthy()
    expect(screen.getByText('B: fix some')).toBeTruthy()
    expect(screen.getByText('Empfehlung')).toBeTruthy()
    expect(screen.getByText('A', { selector: '[data-slot="goal-recommendation"]' })).toBeTruthy()
  })

  it('marks a waiting criterion with a watch glyph and label', () => {
    renderOpenGoal()

    expect(screen.getByText(/^Offen · 2$/)).toBeTruthy()

    const waitingRow = screen.getByText('Waiting criterion').closest('[data-slot="status-row"]')!
    const openRow = screen.getByText('Open criterion').closest('[data-slot="status-row"]')!

    expect(waitingRow.querySelector('.codicon-watch')).not.toBeNull()
    expect(waitingRow.querySelector('[data-slot="goal-waiting"]')?.textContent).toBe('wartet')
    expect(openRow.querySelector('.codicon-watch')).toBeNull()
    expect(openRow.querySelector('[data-slot="goal-waiting"]')).toBeNull()
  })
})
