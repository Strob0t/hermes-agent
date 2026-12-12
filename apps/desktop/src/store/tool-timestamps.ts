/**
 * `display.desktop_tool_timestamps` — show the start/end stamps on desktop tool call rows.
 * On by default (upstream behaviour); off keeps message stamps and hides only tool row stamps.
 *
 * Display-only: it never mutates model context, so it is prompt-cache safe.
 */

import { atom } from 'nanostores'

export const $toolTimestamps = atom<boolean>(true)

export function setToolTimestampsFromConfig(value: unknown): void {
  $toolTimestamps.set(!(value === false || value === 'false' || value === 0))
}
