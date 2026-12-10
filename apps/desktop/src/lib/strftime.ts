interface DateParts {
  date: Date
  year: number
  month: number
  day: number
  hours: number
  minutes: number
  seconds: number
  ms: number
  offsetMinutes: number
  utc: boolean
}

const PRESETS: Record<string, { pattern: string; utc?: boolean }> = {
  iso: { pattern: '%Y-%m-%dT%H:%M:%S%:z' },
  iso8601: { pattern: '%Y-%m-%dT%H:%M:%S%:z' },
  'iso-ms': { pattern: '%Y-%m-%dT%H:%M:%S.%L%:z' },
  'iso-utc': { pattern: '%Y-%m-%dT%H:%M:%SZ', utc: true },
  rfc3339: { pattern: '%Y-%m-%d %H:%M:%S%:z' },
  time: { pattern: '%H:%M:%S' },
  'time-ms': { pattern: '%H:%M:%S.%L' }
}

const pad = (value: number, width = 2, fill = '0') => String(value).padStart(width, fill)

function intlPart(p: DateParts, options: Intl.DateTimeFormatOptions, type: Intl.DateTimeFormatPartTypes): string {
  const zone = p.utc ? { timeZone: 'UTC' } : {}

  return (
    new Intl.DateTimeFormat(undefined, { ...options, ...zone }).formatToParts(p.date).find(part => part.type === type)
      ?.value ?? ''
  )
}

function offset(p: DateParts, colon: boolean): string {
  const abs = Math.abs(p.offsetMinutes)
  const sign = p.offsetMinutes < 0 ? '-' : '+'

  return `${sign}${pad(Math.floor(abs / 60))}${colon ? ':' : ''}${pad(abs % 60)}`
}

function dayOfYear(p: DateParts): number {
  return Math.round((Date.UTC(p.year, p.month - 1, p.day) - Date.UTC(p.year, 0, 1)) / 86_400_000) + 1
}

const TOKENS: Record<string, (p: DateParts) => string> = {
  '%': () => '%',
  ':z': p => offset(p, true),
  A: p => intlPart(p, { weekday: 'long' }, 'weekday'),
  B: p => intlPart(p, { month: 'long' }, 'month'),
  F: p => `${pad(p.year, 4)}-${pad(p.month)}-${pad(p.day)}`,
  H: p => pad(p.hours),
  I: p => pad(p.hours % 12 || 12),
  L: p => pad(p.ms, 3),
  M: p => pad(p.minutes),
  R: p => `${pad(p.hours)}:${pad(p.minutes)}`,
  S: p => pad(p.seconds),
  T: p => `${pad(p.hours)}:${pad(p.minutes)}:${pad(p.seconds)}`,
  Y: p => pad(p.year, 4),
  Z: p => intlPart(p, { timeZoneName: 'short' }, 'timeZoneName'),
  a: p => intlPart(p, { weekday: 'short' }, 'weekday'),
  b: p => intlPart(p, { month: 'short' }, 'month'),
  d: p => pad(p.day),
  e: p => pad(p.day, 2, ' '),
  f: p => pad(p.ms * 1000, 6),
  j: p => pad(dayOfYear(p), 3),
  m: p => pad(p.month),
  p: p => (p.hours < 12 ? 'AM' : 'PM'),
  s: p => String(Math.floor(p.date.getTime() / 1000)),
  y: p => pad(p.year % 100),
  z: p => offset(p, false)
}

function dateParts(date: Date, utc: boolean): DateParts {
  return utc
    ? {
        date,
        year: date.getUTCFullYear(),
        month: date.getUTCMonth() + 1,
        day: date.getUTCDate(),
        hours: date.getUTCHours(),
        minutes: date.getUTCMinutes(),
        seconds: date.getUTCSeconds(),
        ms: date.getUTCMilliseconds(),
        offsetMinutes: 0,
        utc
      }
    : {
        date,
        year: date.getFullYear(),
        month: date.getMonth() + 1,
        day: date.getDate(),
        hours: date.getHours(),
        minutes: date.getMinutes(),
        seconds: date.getSeconds(),
        ms: date.getMilliseconds(),
        offsetMinutes: -date.getTimezoneOffset(),
        utc
      }
}

/**
 * strftime-style formatting in local time. A preset name (`iso`, `iso-ms`, `iso-utc`, `rfc3339`,
 * `time`, `time-ms`; case-insensitive) selects a fixed pattern. Unknown `%` tokens stay as text.
 */
export function formatStrftime(date: Date, pattern: string): string {
  const preset = PRESETS[pattern.trim().toLowerCase()]
  const parts = dateParts(date, preset?.utc ?? false)

  return (preset?.pattern ?? pattern).replace(/%(:z|.)/g, (match, token: string) =>
    TOKENS[token] ? TOKENS[token](parts) : match
  )
}
