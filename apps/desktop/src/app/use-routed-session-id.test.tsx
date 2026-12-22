import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { $diskPluginsScanPending } from '@/contrib/disk-plugins-scan'
import { registry } from '@/contrib/registry'
import { $sessions } from '@/store/session'
import type { SessionInfo } from '@/types/hermes'

import { ROUTES_AREA } from './routes'
import { useRoutedSessionId, useRoutePendingPluginScan } from './use-routed-session-id'

const SESSION_ID = 'local-routed-after-scan'

afterEach(() => {
  cleanup()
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

describe('useRoutePendingPluginScan', () => {
  it('follows the end of the first disk plugin scan', () => {
    $diskPluginsScanPending.set(true)

    const { result } = renderHook(() => useRoutePendingPluginScan('/first-mate'))

    expect(result.current).toBe(true)

    act(() => $diskPluginsScanPending.set(false))

    expect(result.current).toBe(false)
  })

  it('ends once the session list has the routed session', () => {
    $diskPluginsScanPending.set(true)

    const { result } = renderHook(() => useRoutePendingPluginScan(`/${SESSION_ID}`))

    expect(result.current).toBe(true)

    act(() => $sessions.set([{ id: SESSION_ID } as SessionInfo]))

    expect(result.current).toBe(false)
  })

  it('ends once a plugin registers the route', () => {
    $diskPluginsScanPending.set(true)

    const { result } = renderHook(() => useRoutePendingPluginScan('/first-mate'))

    expect(result.current).toBe(true)

    let dispose = () => {}

    act(() => {
      dispose = registry.register({
        area: ROUTES_AREA,
        data: { path: '/first-mate' },
        id: 'test/first-mate',
        render: () => null,
        source: 'test'
      })
    })

    expect(result.current).toBe(false)

    act(() => dispose())
  })

  it('stays false for a disabled surface', () => {
    $diskPluginsScanPending.set(true)

    expect(renderHook(() => useRoutePendingPluginScan('/first-mate', false)).result.current).toBe(false)
  })
})
