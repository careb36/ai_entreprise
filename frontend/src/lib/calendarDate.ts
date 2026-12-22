/**
 * A calendar day (`2026-01-09`, a sprint's start date) in the reader's way:
 * "Jan 9, 2026", "9 ene 2026". Read and written in UTC, so no time zone moves
 * it to the day before. A value that is not a date comes back as it is.
 */
export function formatCalendarDate(value: string, locale: string): string {
  const day = new Date(`${value.slice(0, 10)}T00:00:00Z`)
  if (Number.isNaN(day.getTime())) return value
  return new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeZone: 'UTC' }).format(day)
}
