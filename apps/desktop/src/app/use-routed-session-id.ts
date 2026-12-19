import { useStore } from '@nanostores/react'

import { $diskPluginsScanPending } from '@/contrib/disk-plugins-scan'

import { routeSessionId } from './routes'

/** The session of `pathname`, re-read when the first disk plugin scan ends
 *  (`routeSessionId` reads that state). A tile passes its own session: a tile
 *  IS its session, no route involved. */
export function useRoutedSessionId(pathname: string, tileSessionId?: null | string): null | string {
  const scanPending = useStore($diskPluginsScanPending)

  return tileSessionId === undefined ? readRoutedSessionId(pathname, scanPending) : tileSessionId
}

/** `scanPending` is an argument only so the React Compiler keys its memo on it:
 *  `routeSessionId` reads the scan state from the store, out of the compiler's view. */
function readRoutedSessionId(pathname: string, _scanPending: boolean): null | string {
  return routeSessionId(pathname)
}
