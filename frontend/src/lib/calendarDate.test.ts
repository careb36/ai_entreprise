import { describe, expect, it } from 'vitest'
import { formatCalendarDate } from './calendarDate'

describe('formatCalendarDate', () => {
  it.each([
    ['2026-01-09', 'en', 'Jan 9, 2026'],
    ['2026-01-09', 'es', '9 ene 2026'],
    ['2026-01-01T00:00:00', 'en', 'Jan 1, 2026'],
    ['soon', 'en', 'soon'],
  ])('writes %s in %s as %s', (value, locale, written) => {
    expect(formatCalendarDate(value, locale)).toBe(written)
  })
})
