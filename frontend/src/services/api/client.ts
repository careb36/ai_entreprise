import { IDEMPOTENCY_HEADER } from './idempotency'
import { limitedText, reasonIn, sessionUncheckedText, statusText, unansweredText } from './errorText'
import { DEFAULT_WAIT_SECONDS, pausedSeconds, readRateLimit } from './rateLimit'

// The packaged desktop app serves the page and forwards /v1 from one local
// origin (frontend/electron/local-server.ts), so its build calls the API on
// the page's own origin; `vite build --mode electron` sets the flag.
export const API_BASE = import.meta.env.VITE_API_SAME_ORIGIN === 'true' ? '' : import.meta.env.VITE_API_URL || 'http://localhost:8000'
const TIMEOUT_MS = 90_000
const MAX_RETRIES = 2

// ── Error types ───────────────────────────────────────────────────────────────

export class ApiError extends Error {
  /** The server's own `detail` message, when the error body carried one. */
  public detail?: string
  /** On a 429, how many seconds to wait before asking again. */
  public retryAfter?: number

  constructor(public status: number, message: string, detail?: string, public data?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.detail = detail
  }
}

/** What to show for any failure: the server's reason when present, else the error's own (translated) message. */
export function errorDetail(error: unknown): string {
  if (error instanceof ApiError) return error.detail || error.message
  return error instanceof Error ? error.message : String(error)
}

/** A request that got no answer (a time-out, a lost connection): a write may still have been done. */
export function isUnanswered(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 0
}

/** A repeat came while the first request with its key still runs: nothing failed, it is too soon to ask. */
export function isStillRunning(error: unknown): error is ApiError {
  return error instanceof ApiError && (error.data as { code?: unknown } | undefined)?.code === 'idempotency_in_progress'
}

export function isClientError(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status >= 400 && error.status < 500
}

/**
 * A polled query's next interval: *ms*, none after a 4xx, which asking again
 * does not fix, and after a 429 once the wait the server asked for is over.
 */
export function pollEvery(error: unknown, ms: number): number | false {
  if (!isClientError(error)) return ms
  return error.status === 429 ? Math.max(ms, (error.retryAfter ?? DEFAULT_WAIT_SECONDS) * 1000) : false
}

// ── Core fetch ───────────────────────────────────────────────────────────────

interface FetchOptions extends RequestInit {
  /** Part of the signed-in session: a 401 tries one refresh (default true). */
  auth?: boolean
  params?: Record<string, string | number>
  /** Retry 5xx responses (default: unless `once`). A 503 that means "not connected" should not. */
  retryServerErrors?: boolean
  /**
   * Never sent again after a time-out, a network error or a 5xx: the server
   * may have done it. The default for every write (RFC 9110 §9.2.2). A write
   * passes `once: false` only where its endpoint gives the same result twice.
   */
  once?: boolean
  timeoutMs?: number; _attempt?: number
  _refreshed?: boolean; _csrfReloaded?: boolean
}

let onUnauthorized: (() => void) | null = null

export function setOnUnauthorized(handler: (() => void) | null) {
  onUnauthorized = handler
}

// ── Browser session (issue #524, docs/archive/design/SESSIONS.md) ───────────────────
// The access and refresh tokens are HttpOnly cookies the backend sets: this
// module never sees them. It sends cookies (`credentials: 'include'`), the
// CSRF header on unsafe methods, and on a 401 tries one refresh.

/** What the auth store tells the client; the client imports no store. */
export interface SessionHooks {
  /** Changes on every sign-in and sign-out; null while signed out. */
  current: () => number | null
  /** The refresh was refused: end session *epoch* if it is still the current
   * one, and say whether it was. */
  expired: (epoch: number) => boolean
}

let sessionHooks: SessionHooks | null = null

export function setSessionHooks(hooks: SessionHooks | null) {
  sessionHooks = hooks
}

export const CSRF_COOKIE = 'fabrique_csrf'
export const CSRF_HEADER = 'X-Fabrique-CSRF'
const UNSAFE = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])
/** Routes whose 401 means "wrong credentials", never "refresh and retry". */
const NO_REFRESH = new Set(['/v1/auth/login', '/v1/auth/refresh', '/v1/auth/logout', '/v1/auth/sso/exchange'])

// The CSRF value is not a credential (it is useless without the HttpOnly
// cookie); it is kept in memory only, for a page that cannot read the API's
// cookie because it is served from another host.
let csrfMemory: string | null = null

export function setCsrfToken(token: string | null) {
  csrfMemory = token
}

function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null
  for (const part of document.cookie.split(';')) {
    const [key, ...rest] = part.trim().split('=')
    if (key === name) return decodeURIComponent(rest.join('='))
  }
  return null
}

function csrfToken(): string | null {
  return readCookie(CSRF_COOKIE) || csrfMemory
}

/**
 * A 403 that says the CSRF header was missing (the page could not read the
 * API host's cookie and lost its memory on reload): ask the API for the value
 * once. `reloaded` when there is one to resend with, and nothing was done the
 * first time; `none` when the API has none; `unknown` when it did not say.
 */
async function reloadCsrf(response: Response): Promise<'reloaded' | 'none' | 'unknown'> {
  if (response.status !== 403 || response.headers?.get(CSRF_HEADER) !== 'required') return 'none'
  csrfMemory = null
  try {
    const answer = await fetch(`${API_BASE}/v1/auth/csrf`, { credentials: 'include' })
    if (!answer.ok) return 'unknown'
    csrfMemory = (await answer.json())?.csrf_token ?? null
  } catch {
    return 'unknown'
  }
  return csrfMemory !== null ? 'reloaded' : 'none'
}

/** `expired` only when the server said so; `unavailable` when it could not say; `limited` when it asked to wait. */
type RefreshOutcome = 'refreshed' | 'raced' | 'limited' | 'expired' | 'unavailable'
// How long the last `limited` refresh asked to wait, in seconds.
let refreshWait = DEFAULT_WAIT_SECONDS
let refreshing: Promise<RefreshOutcome> | null = null

/** One refresh at a time per tab; a 409 means another tab just did it, a 429 that it is too soon to ask. */
function refreshSession(): Promise<RefreshOutcome> {
  refreshing ??= (async (): Promise<RefreshOutcome> => {
    try {
      const send = () => {
        const headers = new Headers()
        const csrf = csrfToken()
        if (csrf) headers.set(CSRF_HEADER, csrf)
        return fetch(`${API_BASE}/v1/auth/refresh`, { method: 'POST', credentials: 'include', headers })
      }
      let response = await send()
      const csrf = await reloadCsrf(response)
      if (csrf === 'unknown') return 'unavailable'
      if (csrf === 'reloaded') response = await send()
      if (response.ok) return 'refreshed'
      if (response.status === 429) {
        refreshWait = readRateLimit(response, (await readDetail(response))[1])
        return 'limited'
      }
      if (response.status === 409) return 'raced'
      // Over: a 401, or a CSRF 403 that a fresh value did not solve.
      const csrfRefused = response.status === 403 && response.headers?.get(CSRF_HEADER) === 'required'
      return response.status === 401 || csrfRefused ? 'expired' : 'unavailable'
    } catch {
      return 'unavailable'
    } finally {
      refreshing = null
    }
  })()
  return refreshing
}

/**
 * After a 401 on a request sent with session *epoch*: whether to resend it.
 * A refresh the server refuses, or a resent request refused again, ends the
 * session. A refresh that got no usable answer keeps it: a temporary error,
 * and the next request tries again.
 */
async function recoverFrom401(endpoint: string, epoch: number | null, retried: boolean): Promise<boolean> {
  if (epoch === null || NO_REFRESH.has(endpoint.split('?')[0])) return false
  if (sessionHooks?.current() !== epoch) return false // a newer session: not ours to end
  if (!retried) {
    const outcome = await refreshSession()
    if (outcome === 'limited') throw limited(refreshWait) // the session is still good
    if (outcome === 'unavailable') throw new ApiError(503, sessionUncheckedText())
    if (outcome !== 'expired') return true
  }
  if (sessionHooks?.expired(epoch)) onUnauthorized?.()
  return false
}

/** The 429 of a request refused, or not sent, because it is too soon to ask. */
function limited(seconds: number, data?: unknown): ApiError {
  const error = new ApiError(429, limitedText(seconds), undefined, data)
  error.retryAfter = seconds
  return error
}

/** The `ApiError` of a refused response; a rate limit's wait is noted, and nothing resends the request. */
async function refused(response: Response): Promise<ApiError> {
  const [detail, data] = await readDetail(response)
  if (response.status !== 429) return new ApiError(response.status, statusText(response.status), detail, data)
  const seconds = readRateLimit(response, data)
  if ((data as { code?: unknown } | undefined)?.code === 'rate_limited') return limited(seconds, data)
  const error = new ApiError(429, statusText(429), detail, data) // another refusal, with its own reason
  error.retryAfter = seconds
  return error
}

/** While the caller's budget is spent, refuse here instead of asking (signing in and out is always sent). */
function refuseWhilePaused(endpoint: string) {
  const seconds = endpoint.startsWith('/v1/auth/') ? 0 : pausedSeconds()
  if (seconds > 0) throw limited(seconds)
}

export async function fetchApi<T>(endpoint: string, options: FetchOptions = {}): Promise<T> {
  refuseWhilePaused(endpoint)
  const { params, _attempt = 0, _refreshed = false, _csrfReloaded = false, auth = true, timeoutMs = TIMEOUT_MS, ...rest } = options
  const write = UNSAFE.has((rest.method ?? 'GET').toUpperCase())
  const { once = write, retryServerErrors = !once, ...fetchOptions } = rest
  const kind = !write ? 'read' : new Headers(rest.headers).has(IDEMPOTENCY_HEADER) ? 'repeatable' : 'write'

  let url = `${API_BASE}${endpoint}`
  if (params) {
    const searchParams = new URLSearchParams(
      Object.fromEntries(Object.entries(params).map(([k, v]) => [k, String(v)]))
    )
    url += `?${searchParams.toString()}`
  }

  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)

  try {
    const epoch = auth ? (sessionHooks?.current() ?? null) : null
    const headers = new Headers(fetchOptions.headers)
    if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
    if (write) {
      const csrf = csrfToken()
      if (csrf) headers.set(CSRF_HEADER, csrf)
    }

    const response = await fetch(url, {
      ...fetchOptions,
      credentials: 'include',
      signal: controller.signal,
      headers,
    })

    clearTimeout(timer)

    if (!response.ok) {
      if (response.status === 401 && (await recoverFrom401(endpoint, epoch, _refreshed))) {
        return fetchApi<T>(endpoint, { ...options, _refreshed: true })
      }
      if (!_csrfReloaded && (await reloadCsrf(response)) === 'reloaded') {
        return fetchApi<T>(endpoint, { ...options, _csrfReloaded: true })
      }
      if (response.status >= 500 && retryServerErrors && _attempt < MAX_RETRIES) {
        await delay(600 * (_attempt + 1))
        return fetchApi<T>(endpoint, { ...options, _attempt: _attempt + 1 })
      }
      throw await refused(response)
    }

    if (response.status === 204) return undefined as unknown as T
    return response.json() as Promise<T>

  } catch (err) {
    clearTimeout(timer)
    if (err instanceof ApiError) throw err
    if ((err as Error).name === 'AbortError') {
      if (!once && _attempt < MAX_RETRIES) return fetchApi<T>(endpoint, { ...options, _attempt: _attempt + 1 })
      throw new ApiError(0, unansweredText('timeout', kind))
    }
    if (!once && _attempt < MAX_RETRIES) {
      await delay(600 * (_attempt + 1))
      return fetchApi<T>(endpoint, { ...options, _attempt: _attempt + 1 })
    }
    throw new ApiError(0, unansweredText('network', kind))
  }
}

/** A GET with the session's cookies, refreshed once on a 401. */
async function getWithSession(endpoint: string): Promise<Response> {
  refuseWhilePaused(endpoint)
  const epoch = sessionHooks?.current() ?? null
  const send = () => fetch(`${API_BASE}${endpoint}`, { credentials: 'include' })
  const response = await send()
  if (response.status === 401 && (await recoverFrom401(endpoint, epoch, false))) return send()
  return response
}

/** GET a file with the user's session; the caller saves it. */
export async function fetchBlob(endpoint: string): Promise<{ blob: Blob; filename: string | null }> {
  const response = await getWithSession(endpoint)
  if (!response.ok) {
    throw await refused(response)
  }
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const match = /filename="?([^";]+)"?/.exec(disposition)
  return { blob: await response.blob(), filename: match ? match[1] : null }
}

/**
 * GET a body with its response headers and the user's session (a run's full
 * log, whose `X-Log-*` headers say what the backend observed). A refusal is an
 * `ApiError` whose `data` is the body's `detail` as sent.
 */
export async function fetchWithHeaders(endpoint: string): Promise<{ blob: Blob; headers: Headers }> {
  const response = await getWithSession(endpoint)
  if (!response.ok) {
    throw await refused(response)
  }
  return { blob: await response.blob(), headers: response.headers }
}

/**
 * GET a text body with the user's session (a Markdown document). A refusal is
 * an `ApiError` with the body's `detail` when it has one.
 */
export async function fetchText(endpoint: string): Promise<string> {
  const response = await getWithSession(endpoint)
  if (!response.ok) {
    throw await refused(response)
  }
  return response.text()
}

/** The body's `detail` as a message and as sent (an object carries more, e.g. a 409's findings). */
async function readDetail(response: Response): Promise<[string | undefined, unknown]> {
  try {
    const body = await response.json()
    return [reasonIn(body?.detail, body), body?.detail]
  } catch {
    return [undefined, undefined]
  }
}

function delay(ms: number) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

// ── Base methods ──────────────────────────────────────────────────────────────

/** The generic verbs every domain's endpoints call through (`api.get`, `api.post`, ...). */
export function createHttp() {
  return {
  get: <T>(endpoint: string, params?: Record<string, string | number>) =>
    fetchApi<T>(endpoint, { method: 'GET', params }),

  post: <T>(endpoint: string, data?: unknown) =>
    fetchApi<T>(endpoint, { method: 'POST', body: data ? JSON.stringify(data) : undefined }),

  put: <T>(endpoint: string, data: unknown) =>
    fetchApi<T>(endpoint, { method: 'PUT', body: JSON.stringify(data) }),

  patch: <T>(endpoint: string, data: unknown) =>
    fetchApi<T>(endpoint, { method: 'PATCH', body: JSON.stringify(data) }),

  delete: <T>(endpoint: string, data?: unknown) =>
    fetchApi<T>(endpoint, { method: 'DELETE', body: data ? JSON.stringify(data) : undefined }),
  }
}

export type Http = ReturnType<typeof createHttp>
