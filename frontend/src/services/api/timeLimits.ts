// How long the page waits for each long request. Giving up before the server
// does reports a failure while the work goes on (and is billed), so each limit
// is above the server's own worst case. The backend computes them from its
// settings (backend/app/routers/request_limits.py) and publishes them in
// `GET /v1/capabilities`; until that is read, these are its figures at the
// default settings, which backend/tests/test_capabilities.py repeats.

export type LongRequest =
  | 'plan_sprint' | 'draft_specification' | 'draft_architecture' | 'discover_team' | 'create_company' | 'start_sprint'

export const DEFAULT_LIMITS: Readonly<Record<LongRequest, number>> = {
  plan_sprint: 1780,
  draft_specification: 1590,
  draft_architecture: 1650,
  discover_team: 1038,
  create_company: 440,
  start_sprint: 120,
}

/** The longest delay a browser timer holds (2^31 - 1 ms); a longer one fires at once. */
const MAX_TIMER_MS = 2_147_483_647

let limits: Record<LongRequest, number> = { ...DEFAULT_LIMITS }

/** Take the backend's figures; what it does not publish, or publishes wrongly, keeps the default. */
export function setTimeLimits(published: unknown) {
  const given = (published ?? {}) as Record<string, unknown>
  limits = { ...DEFAULT_LIMITS }
  for (const name of Object.keys(DEFAULT_LIMITS) as LongRequest[]) {
    const seconds = given[name]
    if (typeof seconds === 'number' && Number.isFinite(seconds) && seconds > 0) limits[name] = seconds
  }
}

export function timeLimitMs(name: LongRequest): number {
  return Math.min(limits[name] * 1000, MAX_TIMER_MS)
}
