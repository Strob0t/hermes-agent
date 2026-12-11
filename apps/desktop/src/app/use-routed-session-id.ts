import { useStore } from '@nanostores/react'

import { $diskPluginsScanPending } from '@/contrib/disk-plugins-scan'

import { routeSessionId } from './routes'

/** The session of `pathname`, re-read when the first disk plugin scan ends
 *  (`routeSessionId` reads that state). A tile passes its own session: a tile
 *  IS its session, no route involved. */
export function useRoutedSessionId(pathname: string, tileSessionId?: null | string): null | string {
  useStore($diskPluginsScanPending)

  return tileSessionId === undefined ? routeSessionId(pathname) : tileSessionId
}
