// The wait after a 429 on the caller's whole budget (backend/app/rate_limit.py,
// issue #954). The server names it in seconds; until it ends every request the
// page makes is answered here, without being sent, so pollers and several
// queries at once never turn into a storm of refused requests.

/** The longest wait believed, so a wrong value cannot stop the page for long. */
const MAX_WAIT_SECONDS = 3600
/** When a 429 says nothing (a proxy in front of the API). */
export const DEFAULT_WAIT_SECONDS = 60

let pausedUntil = 0
let onRateLimited: ((seconds: number) => void) | null = null

/** Called once when a wait starts, with its length in seconds. */
export function setOnRateLimited(handler: ((seconds: number) => void) | null) {
  onRateLimited = handler
}

/** How many seconds are left before the API may be asked again; 0 when it may. */
export function pausedSeconds(): number {
  return Math.max(0, Math.ceil((pausedUntil - Date.now()) / 1000))
}

/** Forget the wait (tests). */
export function resumeRequests() {
  pausedUntil = 0
}

/**
 * How long a 429 asks to wait, from its body or its `Retry-After`. One on the
 * whole budget (`scope: "api"`) pauses the page's requests; one on a single
 * route's own limit (sign-in, the support assistant) concerns that route only.
 */
export function readRateLimit(response: Response, detail: unknown): number {
  const body = (detail && typeof detail === 'object' ? detail : {}) as { scope?: unknown; retry_after_seconds?: unknown }
  const stated = Number(body.retry_after_seconds ?? response.headers?.get('Retry-After') ?? NaN)
  const seconds = Number.isFinite(stated) && stated > 0 ? Math.min(Math.ceil(stated), MAX_WAIT_SECONDS) : DEFAULT_WAIT_SECONDS
  if (body.scope === 'api') {
    const waiting = pausedSeconds() > 0
    pausedUntil = Math.max(pausedUntil, Date.now() + seconds * 1000)
    if (!waiting) onRateLimited?.(seconds)
  }
  return seconds
}
