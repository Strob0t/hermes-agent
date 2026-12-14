import {
  AssistantRuntimeProvider,
  type ThreadMessage,
  ThreadPrimitive,
  useExternalStoreRuntime
} from '@assistant-ui/react'
import { cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { $displayTimestamps } from '@/store/display-timestamps'
import { $interimTimestamps, setInterimTimestampsFromConfig } from '@/store/interim-timestamps'

import { InterimTimelineTimestamp, MessageTimelineTimestamp, TimelineTimestamp } from './timeline-timestamp'

const timestamp = new Date('2026-05-01T00:00:00.000Z').getTime() / 1000
const completedAt = timestamp + 5
const stamps = (container: HTMLElement) => container.querySelectorAll('[data-slot="timeline-timestamp"]')

afterEach(cleanup)

beforeEach(() => {
  $displayTimestamps.set(true)
  $interimTimestamps.set(true)
})

describe('setInterimTimestampsFromConfig', () => {
  it('turns off only for false forms, defaulting on', () => {
    expect($interimTimestamps.get()).toBe(true)

    for (const off of [false, 'false', 0]) {
      setInterimTimestampsFromConfig(true)
      setInterimTimestampsFromConfig(off)
      expect($interimTimestamps.get()).toBe(false)
    }

    for (const on of [true, 'true', 1, undefined, null, '']) {
      setInterimTimestampsFromConfig(false)
      setInterimTimestampsFromConfig(on)
      expect($interimTimestamps.get()).toBe(true)
    }
  })
})

describe('InterimTimelineTimestamp display.desktop_interim_timestamps gate', () => {
  it('renders the stamp by default', () => {
    const { container } = render(<InterimTimelineTimestamp completedAt={completedAt} timestamp={timestamp} />)

    expect(stamps(container)).toHaveLength(1)
  })

  it('renders nothing when interim timestamps are off', () => {
    $interimTimestamps.set(false)
    const { container } = render(<InterimTimelineTimestamp completedAt={completedAt} timestamp={timestamp} />)

    expect(stamps(container)).toHaveLength(0)
  })

  it('keeps plain stamps when interim timestamps are off', () => {
    $interimTimestamps.set(false)
    const { container } = render(<TimelineTimestamp timestamp={timestamp} />)

    expect(stamps(container)).toHaveLength(1)
  })

  it('still follows display.timestamps', () => {
    $displayTimestamps.set(false)
    const { container } = render(<InterimTimelineTimestamp timestamp={timestamp} />)

    expect(stamps(container)).toHaveLength(0)
  })
})

function oneTextPartMessage(): ThreadMessage {
  return {
    id: 'a1',
    role: 'assistant',
    content: [{ type: 'text', text: 'done', timestamp, completedAt }],
    createdAt: new Date(timestamp * 1000),
    status: { type: 'complete', reason: 'stop' },
    metadata: { custom: { timelineTimestamp: timestamp, timelineCompletedAt: completedAt } }
  } as unknown as ThreadMessage
}

/** The part stamp and the message footer stamp, as in assistant-message.tsx and message-parts.tsx. */
function StampedMessage() {
  return (
    <div>
      <InterimTimelineTimestamp completedAt={completedAt} timestamp={timestamp} />
      <MessageTimelineTimestamp suppressIfDuplicatePart />
    </div>
  )
}

function Chat() {
  const runtime = useExternalStoreRuntime<ThreadMessage>({
    messages: [oneTextPartMessage()],
    isRunning: false,
    onNew: async () => {}
  })

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Messages components={{ Message: StampedMessage }} />
    </AssistantRuntimeProvider>
  )
}

describe('MessageTimelineTimestamp with a 1-part message', () => {
  it('shows 1 stamp by default (the footer defers to the part)', () => {
    const { container } = render(<Chat />)

    expect(stamps(container)).toHaveLength(1)
  })

  it('shows 1 stamp when interim timestamps are off (the footer keeps it)', () => {
    $interimTimestamps.set(false)
    const { container } = render(<Chat />)

    expect(stamps(container)).toHaveLength(1)
  })
})
