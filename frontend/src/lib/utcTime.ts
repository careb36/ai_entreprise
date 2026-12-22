/** The moment a backend timestamp names: one written without a zone is UTC. */
export function parseUtc(iso: string): Date {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`)
}

/** A backend timestamp written without a zone is UTC: read it as such and show it in the viewer's local time. */
export function localTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const date = parseUtc(iso)
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString()
}
