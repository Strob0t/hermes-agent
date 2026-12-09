import { atom } from 'nanostores'

export const DEFAULT_WIDGET_INTENT_MAX_CHARS = 4000
export const WIDGET_INTENT_MAX_CHARS_CEILING = 64000

export function normalizeWidgetIntentMaxChars(value: unknown): number {
  return typeof value === 'number' &&
    Number.isInteger(value) &&
    value >= 1 &&
    value <= WIDGET_INTENT_MAX_CHARS_CEILING
    ? value
    : DEFAULT_WIDGET_INTENT_MAX_CHARS
}

// Backend config `display.widget_intent_max_chars`; read when a widget frame mounts and per intent.
export const $widgetIntentMaxChars = atom<number>(DEFAULT_WIDGET_INTENT_MAX_CHARS)

export function setWidgetIntentMaxCharsFromConfig(value: unknown): void {
  $widgetIntentMaxChars.set(normalizeWidgetIntentMaxChars(value))
}
