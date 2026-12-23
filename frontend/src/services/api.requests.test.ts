import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { api, ApiError, errorDetail, isStillRunning, isUnanswered, setOnUnauthorized } from './api'
import { newIntention } from './api/idempotency'
import { DEFAULT_LIMITS, setTimeLimits, timeLimitMs, type LongRequest } from './api/timeLimits'
import { integrationReviewsApi } from './integrationReviews'
import { specificationsApi } from './specifications'
import { architecturesApi } from './architectures'
import { useAuthStore } from '../store/useAuthStore'

function response(status: number, body: unknown = {}, headers: Record<string, string> = {}) {
  return { ok: status < 300, status, headers: new Headers(headers), json: async () => body } as Response
}

/** Never answers: rejects as fetch does once its signal is aborted. */
function silent(_url: unknown, init?: RequestInit): Promise<Response> {
  return new Promise((_, reject) => init?.signal?.addEventListener('abort', () =>
    reject(new DOMException('aborted', 'AbortError'))))
}

/** The request's error, once every wait and retry in it has passed. */
async function failure(request: Promise<unknown>, ms = 10_000): Promise<ApiError> {
  const settled = request.then(() => { throw new Error('answered') }, error => error)
  await vi.advanceTimersByTimeAsync(ms)
  return settled
}

const COMPANY = { company_name: 'Acme' } as Parameters<typeof api.initCompany>[0]
const SPRINT = { company_id: 1, sprint_name: 'S', start_date: '2026-01-01', scope_size: 'S', backlog_items: [] }

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', vi.fn())
})

afterEach(async () => {
  setTimeLimits(undefined)
  setOnUnauthorized(null)
  useAuthStore.setState({ expiresAt: null })
  await i18n.changeLanguage('en')
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('what is sent again (issue #965)', () => {
  const failures: [string, () => void][] = [
    ['a 5xx', () => vi.mocked(fetch).mockResolvedValue(response(503))],
    ['a network error', () => vi.mocked(fetch).mockRejectedValue(new TypeError('Failed to fetch'))],
    ['a time-out', () => vi.mocked(fetch).mockImplementation(silent)],
  ]

  it.each(failures)('sends no write again after %s', async (_name, fail) => {
    const writes = [
      () => api.post('/v1/x', {}), () => api.put('/v1/x', {}), () => api.patch('/v1/x', {}), () => api.delete('/v1/x'),
      () => api.initCompany(COMPANY), () => api.startSprint(SPRINT), () => api.planSprint({ company_id: 1, scope_size: 'S' }),
      () => api.markAllNotificationsRead(),
    ]
    for (const write of writes) {
      vi.mocked(fetch).mockReset()
      fail()
      await failure(write(), 1_800_000)
      expect(fetch).toHaveBeenCalledOnce()
    }
  })

  it.each(failures)('sends a read again after %s', async (_name, fail) => {
    fail()
    await failure(api.get('/v1/x'), 300_000)
    expect(fetch).toHaveBeenCalledTimes(3)
  })

  it('sends again the two writes that give the same result twice', async () => {
    for (const write of [() => api.markNotificationRead(1), () => api.previewRunWindow(1, null)]) {
      vi.mocked(fetch).mockReset()
      vi.mocked(fetch).mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue(response(200, { ok: true }))
      const done = write()
      await vi.advanceTimersByTimeAsync(1_000)
      await expect(done).resolves.toEqual({ ok: true })
      expect(fetch).toHaveBeenCalledTimes(2)
    }
  })

  it('keeps a read that asks the daemon for one try', async () => {
    vi.mocked(fetch).mockResolvedValue(response(503))
    await failure(integrationReviewsApi.diff(1))
    expect(fetch).toHaveBeenCalledOnce()
  })

  it('says a write that got no answer may have been done', async () => {
    vi.mocked(fetch).mockImplementation(silent)
    const write = await failure(api.post('/v1/x', {}), 90_000)
    expect(isUnanswered(write)).toBe(true)
    expect(errorDetail(write)).toMatch(/check before you repeat it/)
    const read = await failure(api.get('/v1/x'), 300_000)
    expect(errorDetail(read)).toBe('The server did not answer in time. Try again.')
    expect(isUnanswered(new ApiError(500, 'x'))).toBe(false)
  })
})

describe('a creation sent again by the person', () => {
  const keyOf = (call: number) => new Headers(vi.mocked(fetch).mock.calls[call][1]?.headers).get('Idempotency-Key')

  it('keeps one key while the content is the same, and changes it with the content or once it is done', () => {
    const intention = newIntention()
    const first = intention.keyFor({ a: 1 })
    expect(first).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    expect(intention.keyFor({ a: 1 })).toBe(first)
    const changed = intention.keyFor({ a: 2 })
    expect(changed).not.toBe(first)
    intention.done()
    expect(intention.keyFor({ a: 2 })).not.toBe(changed)
  })

  it('has a key on a page without crypto.randomUUID', () => {
    vi.stubGlobal('crypto', { getRandomValues: (bytes: Uint8Array) => bytes.fill(255) })
    expect(newIntention().keyFor(1)).toBe('ffffffff-ffff-4fff-bfff-ffffffffffff')
  })

  it('sends the key quoted, and none on another write', async () => {
    vi.mocked(fetch).mockResolvedValue(response(200, {}))
    await api.initCompany(COMPANY, 'k-1')
    await api.startSprint(SPRINT, 'k-2')
    await api.startSprint(SPRINT)
    expect([0, 1, 2].map(keyOf)).toEqual(['"k-1"', '"k-2"', null])
  })

  it('says to send it again as it is, only when it carries a key', async () => {
    vi.mocked(fetch).mockImplementation(silent)
    const lost = await failure(api.startSprint(SPRINT, 'k'), 200_000)
    expect(errorDetail(lost)).toMatch(/Send it again without changing anything/)
    expect(isUnanswered(lost)).toBe(true)
    expect(errorDetail(await failure(api.startSprint(SPRINT), 200_000))).toMatch(/check before you repeat it/)
    expect(fetch).toHaveBeenCalledTimes(2)
  })

  it('knows a first attempt that still runs from another conflict', async () => {
    await i18n.changeLanguage('es')
    vi.mocked(fetch).mockResolvedValue(response(409, { detail: { code: 'idempotency_in_progress', message: 'still running' } }))
    const running = await failure(api.startSprint(SPRINT, 'k'))
    expect(isStillRunning(running)).toBe(true)
    expect(errorDetail(running)).toMatch(/^Tu primer intento sigue en marcha/)
    vi.mocked(fetch).mockResolvedValue(response(409, { detail: 'A sprint is running' }))
    expect(isStillRunning(await failure(api.startSprint(SPRINT, 'k')))).toBe(false)
  })
})

describe('how long the page waits (issue #965)', () => {
  const long: [LongRequest, () => Promise<unknown>][] = [
    ['create_company', () => api.initCompany(COMPANY)],
    ['discover_team', () => api.discoverTeam(null, '/x')],
    ['start_sprint', () => api.startSprint(SPRINT)],
    ['plan_sprint', () => api.planSprint({ company_id: 1, scope_size: 'S' })],
    ['plan_sprint', () => api.planSelfImprovementSprint({ company_id: 1, scope_size: 'S' })],
    ['draft_specification', () => specificationsApi.draft({ company_id: 1, brief: 'x' })],
    ['draft_architecture', () => architecturesApi.draft({ specification_id: 1 })],
  ]

  it.each(long)('waits for %s as long as the server may take', async (name, send) => {
    vi.mocked(fetch).mockImplementation(silent)
    let ended = false
    void send().catch(() => { ended = true })
    await vi.advanceTimersByTimeAsync(DEFAULT_LIMITS[name] * 1000 - 1)
    expect(ended).toBe(false)
    await vi.advanceTimersByTimeAsync(2)
    expect(ended).toBe(true)
  })

  it("takes the backend's figures from the capabilities, and only usable ones", async () => {
    vi.mocked(fetch).mockResolvedValue(response(200, { request_limits: { plan_sprint: 4000, discover_team: 0, create_company: 'x' } }))
    await api.capabilities()
    expect(timeLimitMs('plan_sprint')).toBe(4_000_000)
    expect(timeLimitMs('discover_team')).toBe(DEFAULT_LIMITS.discover_team * 1000)
    expect(timeLimitMs('create_company')).toBe(DEFAULT_LIMITS.create_company * 1000)
    setTimeLimits({ plan_sprint: 1e12 })
    expect(timeLimitMs('plan_sprint')).toBe(2 ** 31 - 1) // a longer browser timer fires at once
  })
})

describe('what an error says (issue #965)', () => {
  const said = async (status: number, body: unknown) => {
    vi.mocked(fetch).mockResolvedValue(response(status, body))
    return errorDetail(await failure(api.post('/v1/x', {})))
  }

  it("gives the server's reason: a text, a message or a 422's fields", async () => {
    expect(await said(409, { detail: 'A sprint is running' })).toBe('A sprint is running')
    expect(await said(409, { detail: { message: 'Not approved', findings: [] } })).toBe('Not approved')
    expect(await said(422, { detail: [
      { type: 'missing', loc: ['body', 'company_name'], msg: 'Field required' },
      { type: 'int_type', loc: ['body', 'agents', 0, 'token_budget'], msg: 'Input should be a valid integer' },
    ] })).toBe('Company name: this field is required; Agents › 1 › Token budget: must be a whole number')
    const many = Array.from({ length: 7 }, (_, i) => ({ loc: ['body', `f${i}`], msg: 'bad' }))
    expect(await said(422, { detail: many })).toMatch(/f4: bad; and 2 more$/)
  })

  it('words a coded refusal in the interface language, its state too', async () => {
    const body = {
      detail: 'Only a planned sprint can start; this one is paused', code: 'sprint_not_planned', params: { status: 'paused' },
    }
    expect(await said(409, body)).toBe(body.detail)
    await i18n.changeLanguage('es')
    expect(await said(409, body)).toBe('Solo puede empezar un sprint planificado; el estado de este es «en pausa».')
    // The code inside an object, with the fields its words use.
    expect(await said(409, { detail: { code: 'forge_disabled', message: 'x', forge_policy: 'none', needed_policy: 'publish' } }))
      .toMatch(/política de forja .*es «Solo local».*a «Leer y publicar»/)
    // What the server says about a value is kept as written.
    expect(await said(503, { detail: 'x', code: 'daemon_no_answer', params: { reason: 'no $t(apiErrors.or) {{reason}}' } }))
      .toBe('Ningún daemon del espacio de trabajo respondió: no $t(apiErrors.or) {{reason}}')
  })

  it('words a refusal inside another, a list and a field by its label', async () => {
    await i18n.changeLanguage('es')
    const url = { detail: 'x', code: 'url_scheme', params: { field: 'url', schemes: ['https', 'http'] } }
    expect(await said(400, { detail: 'x', code: 'mcp_server_problem', params: { server: 'docs', problem: url } }))
      .toBe('docs: URL: debe ser una URL https o http.')
    const problems = [
      { detail: 'x', code: 'field_whole', params: { field: 'max_reworks' } },
      { detail: 'said by a newer server', code: 'newer', params: {} },
    ]
    expect(await said(422, { detail: 'x', code: 'limit_problems', params: { problems } }))
      .toMatch(/^Retrabajos por tarea.*: debe ser un número entero\.; said by a newer server$/)
    expect(await said(422, { detail: 'x', code: 'field_text', params: { field: 'margins_mm.top' } })).toBe('Margen superior (mm): debe ser un texto.')
    // A value that is no text of ours is never printed: the server's sentence is.
    expect(await said(422, { detail: 'As sent', code: 'field_text', params: { field: { a: 1 } } })).toBe('As sent')
  })

  it('shows the server\'s own text for a code it has no words for, never a raw object', async () => {
    await i18n.changeLanguage('es')
    expect(await said(409, { detail: 'New here', code: 'from_a_newer_server', params: {} })).toBe('New here')
    expect(await said(409, { detail: 'Text', code: 'sprint_not_planned', params: {} })).toBe('Text')
    expect(await said(409, { detail: 'Text', code: { a: 1 }, params: 'x' })).toBe('Text')
    expect(await said(409, { detail: { code: 'unknown', message: 'Why' } })).toBe('Why')
    expect(await said(409, { detail: { code: 'unknown', rows: [1] } })).toMatch(/^No es posible/)
  })

  it("words the commonest kinds of a 422, with the field's label and its limit", async () => {
    await i18n.changeLanguage('es')
    const detail = [
      { type: 'string_too_long', loc: ['body', 'title'], msg: 'x', params: { max_length: 200 } },
      { type: 'string_too_short', loc: ['body', 'goal'], msg: 'x', params: { min_length: 1 } },
      { type: 'literal_error', loc: ['body', 'role'], msg: 'x', params: { expected: "'Manager' or 'Viewer'" } },
      { type: 'value_error', loc: ['body'], msg: 'x', code: 'feedback_required', params: {} },
      { type: 'less_than_equal', loc: ['body', 'odd_name'], msg: 'Too much' },
    ]
    expect(await said(422, { detail })).toBe([
      'Título: como máximo 200 caracteres', 'Objetivo: este campo es obligatorio', "Rol: debe ser uno de 'Manager' o 'Viewer'",
      'Para rechazar hace falta explicar el motivo.', 'odd_name: Too much',
    ].join('; '))
  })

  it('falls back to a sentence for the status, in the interface language', async () => {
    expect(await said(500, { detail: 'Internal server error', error_id: 'a' })).toBe('The server failed while handling the request.')
    expect(await said(418, {})).toBe('The request failed (418).')
    expect(await said(422, { detail: [] })).toMatch(/^Some of the data/)
    await i18n.changeLanguage('es')
    expect(await said(500, {})).toBe('El servidor falló al procesar la solicitud.')
    expect(await said(504, {})).toBe('El servidor no pudo procesar la solicitud (504).')
  })
})

describe('a refresh that could not be done (issue #965)', () => {
  const csrfRefusal = () => response(403, { detail: 'CSRF token missing or invalid' }, { 'X-Fabrique-CSRF': 'required' })
  const signedOut = vi.fn()

  beforeEach(() => {
    signedOut.mockClear()
    setOnUnauthorized(signedOut)
    useAuthStore.setState(state => ({ expiresAt: Date.now() + 60_000, sessionEpoch: state.sessionEpoch + 1 }))
  })

  const answers = (...refresh: (Response | Error)[]) => {
    vi.mocked(fetch).mockImplementation(async url => {
      if (!/auth\/(refresh|csrf)/.test(String(url))) return response(401)
      const next = refresh.shift()!
      if (next instanceof Error) throw next
      return next
    })
  }

  it.each([
    ['a 500', [response(500)]],
    ['a 503', [response(503)]],
    ['a lost connection', [new TypeError('Failed to fetch')]],
    ['a CSRF value that could not be read', [csrfRefusal(), response(502)]],
    ['a CSRF value lost on the way', [csrfRefusal(), new TypeError('Failed to fetch')]],
  ])('keeps the session after %s, and says so', async (_name, refresh) => {
    answers(...refresh)
    const error = await failure(api.get('/v1/x'))
    expect(error).toMatchObject({ status: 503 })
    expect(errorDetail(error)).toMatch(/still signed in/)
    expect(useAuthStore.getState().expiresAt).not.toBeNull()
    expect(signedOut).not.toHaveBeenCalled()
  })

  it('refreshes at the next request once the server is back', async () => {
    answers(response(503))
    await failure(api.get('/v1/x'))
    vi.mocked(fetch).mockReset()
    vi.mocked(fetch).mockResolvedValueOnce(response(401)).mockResolvedValueOnce(response(200)).mockResolvedValueOnce(response(200, { ok: 1 }))
    await expect(api.get('/v1/x')).resolves.toEqual({ ok: 1 })
  })

  it.each([
    ['a 401', [response(401)]],
    ['a CSRF 403 the API has no value for', [csrfRefusal(), response(200, { csrf_token: null })]],
    ['a CSRF 403 after a fresh value', [csrfRefusal(), response(200, { csrf_token: 'v' }), csrfRefusal()]],
  ])('ends the session after %s', async (_name, refresh) => {
    answers(...refresh)
    await failure(api.get('/v1/x'))
    expect(useAuthStore.getState().expiresAt).toBeNull()
    expect(signedOut).toHaveBeenCalledOnce()
  })
})
