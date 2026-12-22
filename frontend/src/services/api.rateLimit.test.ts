import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError, pollEvery, setOnRateLimited } from './api'
import { resumeRequests } from './api/rateLimit'
import { useAuthStore } from '../store/useAuthStore'

function response(status: number, detail?: unknown, headers: Record<string, string> = {}) {
  return { ok: status < 300, status, headers: new Headers(headers), json: async () => ({ detail }) } as Response
}

const spent = (scope: string, seconds = 20) =>
  response(429, { code: 'rate_limited', scope, message: 'Too many requests.', retry_after_seconds: seconds })

describe('a 429 from the API (issue #954)', () => {
  const said = vi.fn()

  beforeEach(() => {
    vi.useFakeTimers()
    resumeRequests()
    setOnRateLimited(said)
    said.mockClear()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(spent('api')))
  })

  afterEach(() => {
    setOnRateLimited(null)
    resumeRequests()
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('stops every request until the wait is over, and says so once', async () => {
    const refusals = await Promise.all([1, 2, 3].map(() => api.get('/v1/inbox').catch(error => error)))
    expect(refusals.every(error => error instanceof ApiError && error.status === 429 && error.retryAfter === 20)).toBe(true)
    expect(fetch).toHaveBeenCalledTimes(3) // the three already on their way
    expect(said).toHaveBeenCalledExactlyOnceWith(20)

    await vi.advanceTimersByTimeAsync(5_000)
    await expect(api.post('/v1/tasks', {})).rejects.toMatchObject({ status: 429, retryAfter: 15 })
    expect(fetch).toHaveBeenCalledTimes(3)

    await vi.advanceTimersByTimeAsync(15_000)
    vi.mocked(fetch).mockResolvedValue(response(200))
    await api.get('/v1/inbox')
    expect(fetch).toHaveBeenCalledTimes(4)
  })

  it('still lets a person sign out while the wait lasts', async () => {
    await api.get('/v1/inbox').catch(() => undefined)
    vi.mocked(fetch).mockResolvedValue(response(200))
    await api.post('/v1/auth/logout')
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it("does not stop the page for one route's own limit", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(spent('route')).mockResolvedValue(response(200))
    await expect(api.post('/v1/support/chat', {})).rejects.toMatchObject({
      retryAfter: 20, detail: undefined, message: 'Too many requests. Try again in 20 seconds.',
    })
    await vi.advanceTimersByTimeAsync(30_000)
    expect(fetch).toHaveBeenCalledTimes(1) // a refused write is not sent again
    await api.get('/v1/inbox')
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(said).not.toHaveBeenCalled()
  })

  it('reads Retry-After when the body says nothing', async () => {
    vi.mocked(fetch).mockResolvedValue(response(429, undefined, { 'Retry-After': '7' }))
    await expect(api.get('/v1/inbox')).rejects.toMatchObject({ retryAfter: 7 })
  })

  it('keeps the session when the refresh itself is asked to wait', async () => {
    useAuthStore.setState(state => ({ expiresAt: Date.now() + 60_000, sessionEpoch: state.sessionEpoch + 1 }))
    vi.mocked(fetch).mockResolvedValueOnce(response(401)).mockResolvedValue(spent('route'))
    await expect(api.get('/v1/inbox')).rejects.toMatchObject({ status: 429, retryAfter: 20 })
    expect(useAuthStore.getState().expiresAt).not.toBeNull()
    useAuthStore.setState({ expiresAt: null })
  })

  it('polls again after the wait, and not at all after another 4xx', () => {
    const limited = Object.assign(new ApiError(429, 'wait'), { retryAfter: 40 })
    expect(pollEvery(limited, 10_000)).toBe(40_000)
    expect(pollEvery(new ApiError(404, 'gone'), 10_000)).toBe(false)
    expect(pollEvery(null, 10_000)).toBe(10_000)
  })
})
