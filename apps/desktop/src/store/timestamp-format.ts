/**
 * `display.desktop_timestamp_format` — strftime pattern or preset for the desktop transcript
 * timeline stamps. Empty keeps the default locale clock with milliseconds.
 *
 * Display-only: it never mutates model context, so it is prompt-cache safe.
 */

import { atom } from 'nanostores'

export const $timestampFormat = atom<string>('')

export function setTimestampFormatFromConfig(value: unknown): void {
  $timestampFormat.set(typeof value === 'string' ? value : '')
}
