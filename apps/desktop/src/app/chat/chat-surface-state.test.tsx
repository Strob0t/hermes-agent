import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { WEBAPP_LAUNCH_REQUIRED } from '@/lib/browser-launch-session'
import { $desktopBoot } from '@/store/boot'
import { makeSessionInfo } from '@/test/session-info'

import { routeIsLoading, useShowChatBar } from './chat-surface-state'

const initialBoot = $desktopBoot.get()

afterEach(() => {
  cleanup()
  $desktopBoot.set(initialBoot)
})

describe('useShowChatBar', () => {
  it('keeps the composer for a live chat', () => {
    expect(renderHook(() => useShowChatBar({ resumeExhausted: false })).result.current).toBe(true)
  })

  it('hides the composer once the Webapp tab is signed out', () => {
    const { result } = renderHook(() => useShowChatBar({ resumeExhausted: false }))
    expect(result.current).toBe(true)

    act(() => $desktopBoot.set({ ...initialBoot, error: WEBAPP_LAUNCH_REQUIRED }))

    expect(result.current).toBe(false)
  })

  it('hides the composer when the resume is exhausted', () => {
    expect(renderHook(() => useShowChatBar({ resumeExhausted: true })).result.current).toBe(false)
  })

  it('hides the composer only while the route waits for the plugin scan', () => {
    const { rerender, result } = renderHook(
      (routePendingPluginScan: boolean | undefined) =>
        useShowChatBar({ resumeExhausted: false, routePendingPluginScan }),
      { initialProps: true as boolean | undefined }
    )

    expect(result.current).toBe(false)

    rerender(false)
    expect(result.current).toBe(true)

    rerender(undefined)
    expect(result.current).toBe(true)
  })
})

describe('routeIsLoading', () => {
  const base = {
    activeSessionId: 'runtime-1',
    messagesEmpty: true,
    resumeExhausted: false,
    routedSessionId: null,
    routePendingPluginScan: false,
    routeSessionMismatch: false,
    sessions: []
  }

  it('shows the loader while the route waits for the plugin scan', () => {
    expect(routeIsLoading({ ...base, routePendingPluginScan: true })).toBe(true)
    expect(routeIsLoading(base)).toBe(false)
  })

  it('keeps the loader up only for a routed session with known history', () => {
    const sessions = [makeSessionInfo({ id: 'stored-1', message_count: 3 })]

    expect(routeIsLoading({ ...base, routedSessionId: 'stored-1', sessions })).toBe(true)
    expect(routeIsLoading({ ...base, routedSessionId: 'stored-2', sessions })).toBe(false)
    expect(routeIsLoading({ ...base, sessions })).toBe(false)
  })
})
