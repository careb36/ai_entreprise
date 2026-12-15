import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SsoScimToken } from './SsoScimToken'
import { queryClient } from '../lib/queryClient'
import { useAuthStore } from '../store/useAuthStore'

function response(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const BASE = 'https://fabrique.test/v1/scim/v2/7'
const LIVE = { id: 3, created_by: 'owner@acme.test', created_at: '2026-12-01T10:00:00', last_used_at: null }
// Made per run, never a credential-shaped literal.
const VALUE = `issued-${Math.random().toString(36).slice(2)}`

/** A fake backend: GET answers *settings*, POST issues, DELETE revokes. */
function backend(settings: { token: unknown }, issueStatus = 200) {
  return vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    const path = new URL(url).pathname
    if (path.endsWith('/sso/scim/token') && method === 'POST') {
      return issueStatus === 200
        ? response(200, { base_url: BASE, token: LIVE, value: VALUE })
        : response(issueStatus, { detail: { code: 'sso_session_required', message: 'x' } })
    }
    if (path.endsWith('/sso/scim/token') && method === 'DELETE') return response(204)
    return response(200, { base_url: BASE, ...settings })
  })
}

function renderPanel() {
  useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: 'Owner' }] })
  return render(
    <QueryClientProvider client={queryClient}>
      <SsoScimToken companyId={4} />
    </QueryClientProvider>,
  )
}

describe('SsoScimToken', () => {
  beforeEach(() => queryClient.clear())

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    useAuthStore.getState().logout()
    queryClient.clear()
  })

  it('shows the endpoint, issues a token once and forgets it when dismissed', async () => {
    const fetch = backend({ token: null })
    vi.stubGlobal('fetch', fetch)
    renderPanel()

    expect(await screen.findByDisplayValue(BASE)).toBeInTheDocument()
    expect(screen.getByText('No token: SCIM is off for this connection.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Issue token' }))

    expect(await screen.findByDisplayValue(VALUE)).toBeInTheDocument()
    expect(screen.getByText(/shown only this once/)).toBeInTheDocument()
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(new URL(post![0]).pathname).toBe('/v1/companies/4/sso/scim/token')

    fireEvent.click(screen.getByRole('button', { name: 'Dismiss the token' }))
    expect(screen.queryByDisplayValue(VALUE)).not.toBeInTheDocument()
  })

  it('asks before rotating or revoking a live token', async () => {
    const fetch = backend({ token: LIVE })
    vi.stubGlobal('fetch', fetch)
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderPanel()

    expect(await screen.findByText(/Issued .* by owner@acme.test/)).toBeInTheDocument()
    expect(screen.getByText('Never')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Rotate token' }))
    fireEvent.click(screen.getByRole('button', { name: 'Revoke token' }))
    expect(confirm).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls.every(([, init]) => (init?.method ?? 'GET') === 'GET')).toBe(true)

    confirm.mockReturnValue(true)
    fireEvent.click(screen.getByRole('button', { name: 'Revoke token' }))
    await waitFor(() => expect(fetch.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(true))
  })

  it('says why an Owner without an SSO session cannot issue one', async () => {
    vi.stubGlobal('fetch', backend({ token: null }, 403))
    renderPanel()

    fireEvent.click(await screen.findByRole('button', { name: 'Issue token' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('sign in through it to issue a SCIM token')
  })
})
