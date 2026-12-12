import { cleanup, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { $displayTimestamps } from '@/store/display-timestamps'
import { $toolTimestamps, setToolTimestampsFromConfig } from '@/store/tool-timestamps'

import { TimelineTimestamp, ToolTimelineTimestamp } from './timeline-timestamp'

const timestamp = new Date('2026-05-01T00:00:00.000Z').getTime() / 1000
const stamp = (container: HTMLElement) => container.querySelector('[data-slot="timeline-timestamp"]')

afterEach(cleanup)

beforeEach(() => {
  $displayTimestamps.set(true)
  $toolTimestamps.set(true)
})

describe('setToolTimestampsFromConfig', () => {
  it('turns off only for false forms, defaulting on', () => {
    expect($toolTimestamps.get()).toBe(true)

    for (const off of [false, 'false', 0]) {
      setToolTimestampsFromConfig(true)
      setToolTimestampsFromConfig(off)
      expect($toolTimestamps.get()).toBe(false)
    }

    for (const on of [true, 'true', 1, undefined, null, '']) {
      setToolTimestampsFromConfig(false)
      setToolTimestampsFromConfig(on)
      expect($toolTimestamps.get()).toBe(true)
    }
  })
})

describe('ToolTimelineTimestamp display.desktop_tool_timestamps gate', () => {
  it('renders the stamp by default', () => {
    const { container } = render(<ToolTimelineTimestamp timestamp={timestamp} />)

    expect(stamp(container)).not.toBeNull()
  })

  it('renders nothing when tool timestamps are off', () => {
    $toolTimestamps.set(false)
    const { container } = render(<ToolTimelineTimestamp completedAt={timestamp + 5} timestamp={timestamp} />)

    expect(stamp(container)).toBeNull()
  })

  it('keeps message stamps when tool timestamps are off', () => {
    $toolTimestamps.set(false)
    const { container } = render(<TimelineTimestamp timestamp={timestamp} />)

    expect(stamp(container)).not.toBeNull()
  })

  it('still follows display.timestamps', () => {
    $displayTimestamps.set(false)
    const { container } = render(<ToolTimelineTimestamp timestamp={timestamp} />)

    expect(stamp(container)).toBeNull()
  })
})
