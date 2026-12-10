import { describe, expect, it } from 'vitest'

import { formatStrftime } from './strftime'

const date = new Date(2026, 4, 1, 13, 2, 3, 456)

function offset(colon: boolean): string {
  const minutes = -date.getTimezoneOffset()
  const sign = minutes < 0 ? '-' : '+'
  const abs = Math.abs(minutes)
  const hh = String(Math.floor(abs / 60)).padStart(2, '0')
  const mm = String(abs % 60).padStart(2, '0')

  return colon ? `${sign}${hh}:${mm}` : `${sign}${hh}${mm}`
}

const part = (options: Intl.DateTimeFormatOptions, type: Intl.DateTimeFormatPartTypes) =>
  new Intl.DateTimeFormat(undefined, options).formatToParts(date).find(p => p.type === type)?.value

describe('formatStrftime tokens', () => {
  it.each([
    ['%Y', '2026'],
    ['%y', '26'],
    ['%m', '05'],
    ['%d', '01'],
    ['%e', ' 1'],
    ['%H', '13'],
    ['%I', '01'],
    ['%M', '02'],
    ['%S', '03'],
    ['%p', 'PM'],
    ['%L', '456'],
    ['%f', '456000'],
    ['%j', '121'],
    ['%F', '2026-05-01'],
    ['%T', '13:02:03'],
    ['%R', '13:02'],
    ['%%', '%']
  ])('%s', (token, expected) => {
    expect(formatStrftime(date, token)).toBe(expected)
  })

  it('formats the epoch seconds', () => {
    expect(formatStrftime(date, '%s')).toBe(String(Math.floor(date.getTime() / 1000)))
  })

  it('formats the numeric UTC offset', () => {
    expect(formatStrftime(date, '%z')).toBe(offset(false))
    expect(formatStrftime(date, '%:z')).toBe(offset(true))
  })

  it('formats names through Intl', () => {
    expect(formatStrftime(date, '%a')).toBe(part({ weekday: 'short' }, 'weekday'))
    expect(formatStrftime(date, '%A')).toBe(part({ weekday: 'long' }, 'weekday'))
    expect(formatStrftime(date, '%b')).toBe(part({ month: 'short' }, 'month'))
    expect(formatStrftime(date, '%B')).toBe(part({ month: 'long' }, 'month'))
    expect(formatStrftime(date, '%Z')).toBe(part({ timeZoneName: 'short' }, 'timeZoneName'))
  })

  it('uses AM for morning hours and 12 for midnight', () => {
    expect(formatStrftime(new Date(2026, 4, 1, 0, 5), '%I %p')).toBe('12 AM')
  })

  it('keeps unknown tokens and plain text', () => {
    expect(formatStrftime(date, 'at %H:%M %Q %')).toBe('at 13:02 %Q %')
  })
})

describe('formatStrftime presets', () => {
  it.each([
    ['iso', `2026-05-01T13:02:03${offset(true)}`],
    ['ISO8601', `2026-05-01T13:02:03${offset(true)}`],
    ['iso-ms', `2026-05-01T13:02:03.456${offset(true)}`],
    ['rfc3339', `2026-05-01 13:02:03${offset(true)}`],
    ['time', '13:02:03'],
    ['Time-MS', '13:02:03.456']
  ])('%s', (preset, expected) => {
    expect(formatStrftime(date, preset)).toBe(expected)
  })

  it('iso-utc formats in UTC with a Z suffix', () => {
    expect(formatStrftime(date, 'iso-utc')).toBe(date.toISOString().replace(/\.\d{3}Z$/, 'Z'))
  })
})
