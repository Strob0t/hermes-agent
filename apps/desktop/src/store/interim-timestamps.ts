/**
 * `display.desktop_interim_timestamps` — show stamps on desktop interim text rows and the thinking disclosure.
 * On by default (upstream behaviour); off hides them there, and each assistant message keeps its own stamp.
 *
 * Display-only: it never mutates model context, so it is prompt-cache safe.
 */

import { atom } from 'nanostores'

export const $interimTimestamps = atom<boolean>(true)

export function setInterimTimestampsFromConfig(value: unknown): void {
  $interimTimestamps.set(!(value === false || value === 'false' || value === 0))
}
