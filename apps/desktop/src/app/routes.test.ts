import { afterEach, describe, expect, it } from 'vitest'

import { registry } from '@/contrib/registry'
import { $diskPluginsScanPending } from '@/contrib/runtime-loader'
import { $sessions } from '@/store/session'

import { makeSessionInfo } from '../test/session-info'

import {
  appViewForPath,
  isRoutePendingPluginScan,
  NEW_CHAT_ROUTE,
  primaryRouteSelectedSessionId,
  ROUTES_AREA,
  routeSessionId,
  routeSessionOwnerFromHash,
  sessionRoute,
  sessionRouteOwner,
  SETTINGS_ROUTE
} from './routes'

const SESS_A = 'sess-a'
const SESS_B = 'sess-b'

describe('one-segment paths while the first disk plugin scan is pending', () => {
  const disposers: Array<() => void> = []

  afterEach(() => {
    disposers.splice(0).forEach(dispose => dispose())
    $diskPluginsScanPending.set(false)
    $sessions.set([])
  })

  function registerPluginRoute(path: string) {
    disposers.push(
      registry.register({ area: ROUTES_AREA, data: { path }, id: `test${path}`, render: () => null, source: 'test' })
    )
  }

  it('does not read an unknown path as a session until the scan ends', () => {
    $diskPluginsScanPending.set(true)

    expect(routeSessionId('/first-mate')).toBeNull()
    expect(routeSessionOwnerFromHash('#/first-mate?profile=home')).toBeNull()
    expect(appViewForPath('/first-mate')).not.toBe('extension')

    registerPluginRoute('/first-mate')

    expect(routeSessionId('/first-mate')).toBeNull()
    expect(appViewForPath('/first-mate')).toBe('extension')

    $diskPluginsScanPending.set(false)

    expect(routeSessionId('/first-mate')).toBeNull()
    expect(appViewForPath('/first-mate')).toBe('extension')
  })

  it('keeps the session result for a path that no plugin registers', () => {
    $diskPluginsScanPending.set(true)

    expect(routeSessionId('/sess-late')).toBeNull()

    $diskPluginsScanPending.set(false)

    expect(routeSessionId('/sess-late')).toBe('sess-late')
    expect(appViewForPath('/sess-late')).toBe('chat')
  })

  it('keeps a known session routable while the scan is pending', () => {
    $sessions.set([makeSessionInfo({ id: SESS_A })])
    $diskPluginsScanPending.set(true)

    expect(routeSessionId(sessionRoute(SESS_A))).toBe(SESS_A)
    expect(appViewForPath(sessionRoute(SESS_A))).toBe('chat')
  })

  it.each(['/first-mate', '/local-hidden'])('reports %s as pending until the scan ends', path => {
    $diskPluginsScanPending.set(true)

    expect(isRoutePendingPluginScan(path)).toBe(true)

    $diskPluginsScanPending.set(false)

    expect(isRoutePendingPluginScan(path)).toBe(false)
  })

  it.each([NEW_CHAT_ROUTE, SETTINGS_ROUTE, '/two/segments'])('never reports %s as pending', path => {
    $diskPluginsScanPending.set(true)

    expect(isRoutePendingPluginScan(path)).toBe(false)
  })

  it('does not report a registered plugin route as pending', () => {
    $diskPluginsScanPending.set(true)
    registerPluginRoute('/first-mate')

    expect(isRoutePendingPluginScan('/first-mate')).toBe(false)
  })

  it('does not report a listed session as pending', () => {
    $sessions.set([makeSessionInfo({ id: SESS_A })])
    $diskPluginsScanPending.set(true)

    expect(isRoutePendingPluginScan(sessionRoute(SESS_A))).toBe(false)
  })
})

describe('primaryRouteSelectedSessionId', () => {
  it('prefers the routed session id over a stale/different store selection (#59305)', () => {
    // The route already committed to B while the store selection hasn't
    // caught up yet (still reads A) — the route wins.
    expect(primaryRouteSelectedSessionId(sessionRoute(SESS_B), SESS_A)).toBe(SESS_B)
  })

  it('returns null on the new-chat route even with a leftover selection from the previous chat', () => {
    expect(primaryRouteSelectedSessionId(NEW_CHAT_ROUTE, SESS_A)).toBeNull()
  })

  it('falls back to the store selection on a non-chat route (settings, overlays)', () => {
    expect(primaryRouteSelectedSessionId(SETTINGS_ROUTE, SESS_A)).toBe(SESS_A)
  })
})

describe('sessionRoute owner encoding', () => {
  it('encodes and parses remote and non-default local session route owners', () => {
    const remote = sessionRoute('session-1', { connectionId: 'dados-fly', profile: 'default' })
    expect(remote).toBe('/session-1?connection=dados-fly&profile=default')
    expect(routeSessionId(remote)).toBe('session-1')
    expect(appViewForPath(remote)).toBe('chat')
    expect(sessionRouteOwner('?connection=dados-fly&profile=default')).toEqual({
      connectionId: 'dados-fly',
      profile: 'default'
    })
    expect(routeSessionOwnerFromHash(`#${remote}`)).toEqual({
      connectionId: 'dados-fly',
      profile: 'default'
    })

    const localNamed = sessionRoute('session-1', { connectionId: 'local', profile: 'home' })
    expect(localNamed).toBe('/session-1?profile=home')
    expect(routeSessionOwnerFromHash(`#${localNamed}`)).toEqual({
      connectionId: 'local',
      profile: 'home'
    })

    const localDefault = sessionRoute('session-1', { connectionId: 'local', profile: 'default' })
    expect(localDefault).toBe('/session-1?profile=default')
    expect(routeSessionOwnerFromHash(`#${localDefault}`)).toEqual({
      connectionId: 'local',
      profile: 'default'
    })
    expect(sessionRoute('session-1', { connectionId: 'local', profile: '' })).toBe('/session-1')
    expect(sessionRouteOwner('?connection=dados-fly')).toEqual({
      connectionId: 'dados-fly',
      profile: 'default'
    })
    expect(sessionRouteOwner('?e2e-route-churn=1')).toBeNull()
    expect(routeSessionOwnerFromHash('#/settings?profile=work')).toBeNull()
  })
})
