import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { $diskPluginsScanPending } from '@/contrib/disk-plugins-scan'
import { $sessions } from '@/store/session'
import type { SessionInfo } from '@/types/hermes'

import { useRoutedSessionId } from './use-routed-session-id'

const SESSION_ID = 'local-routed-after-scan'

afterEach(() => {
  $diskPluginsScanPending.set(false)
  $sessions.set([])
})

describe('useRoutedSessionId', () => {
  it('resolves the routed session once the first disk plugin scan ends', () => {
    $diskPluginsScanPending.set(true)
    $sessions.set([])

    const { result } = renderHook(() => useRoutedSessionId(`/${SESSION_ID}`))

    expect(result.current).toBeNull()

    act(() => {
      $sessions.set([{ id: SESSION_ID } as SessionInfo])
      $diskPluginsScanPending.set(false)
    })

    expect(result.current).toBe(SESSION_ID)
  })
})
