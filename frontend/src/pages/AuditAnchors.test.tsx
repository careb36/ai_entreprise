import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AuditAnchors from './AuditAnchors'
import { queryClient } from '../lib/queryClient'
import { useAppStore } from '../store/useAppStore'
import { useAuthStore } from '../store/useAuthStore'

function response(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const coverage = {
  company_id: 4,
  status: 'uncovered_tail',
  head_seq: 9,
  covered_through: 6,
  verified_through: 4,
  segments: [{ from: 1, to: 4, strength: 'verified' }, { from: 5, to: 6, strength: 'claim' }],
  uncovered: { from: 7, to: 9 },
  failures: [],
  anchors: [
    { id: 1, kind: 'tsa', seq: 4, chain_hash: 'h4', anchored_at: '2026-11-15T10:00:00+00:00', reason: 'cadence', status: 'verified', state: 'verified', problem: null, external_ref: null, gen_time: null, tsa_cert_sha256: null },
    { id: 2, kind: 'webhook', seq: 6, chain_hash: 'h6', anchored_at: '2026-11-15T11:00:00+00:00', reason: 'sprint_close', status: 'delivered', state: 'claim', problem: null, external_ref: null, gen_time: null, tsa_cert_sha256: null },
  ],
}

const settings = {
  company_id: 4,
  enabled: true,
  cadence_minutes: 60,
  publish_webhook: true,
  webhook_configured: true,
  tsa_url: 'https://tsa.example.com/',
  tsa_cert_sha256: 'ab'.repeat(32),
  customer_keys: [{ fingerprint: 'ed25519:00ff', public_key: 'pem', added_at: '2026-11-15', retired_at: null }],
  git_tag: false,
  coverage_alert: null,
  coverage_alert_at: null,
  updated_by: 'human:owner@example.invalid',
  updated_at: '2026-11-15T09:00:00',
}

function renderAs(role: 'Owner' | 'Manager' | 'Viewer') {
  useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: role }] })
  return render(
    <QueryClientProvider client={queryClient}>
      <AuditAnchors />
    </QueryClientProvider>,
  )
}

function routed(overrides: Record<string, unknown> = {}) {
  return vi.fn(async (url: string, init?: RequestInit) => {
    const path = new URL(url).pathname
    if (path === '/v1/audit/anchors/settings') return response(200, init?.method === 'PUT' ? settings : (overrides.settings ?? settings))
    if (path === '/v1/audit/checkpoints') {
      return response(200, init?.method === 'POST' ? { id: 1, seq: 4, state: 'verified' } : (overrides.checkpoints ?? { checkpoints: [] }))
    }
    if (path === '/v1/audit/anchors') return response(200, init?.method === 'POST' ? { queued: [{ id: 3 }], coverage } : (overrides.coverage ?? coverage))
    return response(404)
  })
}

describe('AuditAnchors', () => {
  beforeEach(() => {
    queryClient.clear()
    useAppStore.setState({ companyId: 4, companyName: 'Acme' })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    useAuthStore.getState().logout()
    queryClient.clear()
  })

  it('tells a viewer it is for owners and managers, without asking the backend', () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    renderAs('Viewer')
    expect(screen.getByRole('status')).toHaveTextContent('Only owners and managers see the audit anchors. Your role here is Viewer.')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('shows the coverage and the uncovered tail', async () => {
    vi.stubGlobal('fetch', routed())
    renderAs('Manager')
    expect(await screen.findByText('Anchored, with newer rows not covered yet.')).toBeInTheDocument()
    expect(screen.getByText('Rows 7 to 9 are not covered by any external anchor yet.')).toBeInTheDocument()
    expect(screen.getByText('claim (the endpoint\'s copy)')).toBeInTheDocument()
    expect(await screen.findByText('Only an owner changes these settings.')).toBeInTheDocument()
  })

  it('flags an anchor that no longer matches', async () => {
    vi.stubGlobal('fetch', routed({
      coverage: { ...coverage, status: 'anchor_mismatch', failures: [{ anchor_id: 1, kind: 'tsa', seq: 4, reason: 'hash_mismatch' }] },
    }))
    renderAs('Owner')
    expect(await screen.findByText('Timestamp anchor at row 4 no longer matches: hash_mismatch')).toBeInTheDocument()
  })

  it('lets an owner retire a key and a manager anchor now', async () => {
    const fetch = routed()
    vi.stubGlobal('fetch', fetch)
    renderAs('Owner')
    fireEvent.click(await screen.findByRole('button', { name: 'Retire' }))
    await screen.findByText('Saved.')
    const put = fetch.mock.calls.find(([, init]) => init?.method === 'PUT')!
    expect(JSON.parse(put[1]!.body as string)).toMatchObject({ retire_fingerprint: 'ed25519:00ff', enabled: true })
    expect(JSON.parse(put[1]!.body as string)).not.toHaveProperty('tsa_cert_pem')

    fireEvent.click(screen.getByRole('button', { name: 'Anchor now' }))
    expect(await screen.findByText('1 anchor(s) queued.')).toBeInTheDocument()
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect(new URL(post[0]).searchParams.get('company_id')).toBe('4')
  })

  it('lets an owner sign a git tag at each sprint close, and shows the monitor\'s alert', async () => {
    const fetch = routed({ settings: { ...settings, coverage_alert: 'stale', coverage_alert_at: '2026-12-08T10:00:00' } })
    vi.stubGlobal('fetch', fetch)
    renderAs('Owner')
    expect(await screen.findByText(
      'The coverage monitor alerted the owners on 2026-12-08T10:00:00: rows have stayed uncovered past the cadence.',
    )).toBeInTheDocument()
    const box = screen.getByRole('checkbox', { name: 'Sign a git tag in the project\'s repository at each sprint close' })
    expect(box).toHaveAccessibleDescription(/fabrique\.auditSigningKey/)
    fireEvent.click(box)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Saved.')
    const put = fetch.mock.calls.find(([, init]) => init?.method === 'PUT')!
    expect(JSON.parse(put[1]!.body as string)).toMatchObject({ git_tag: true })
  })

  it('downloads an anchor\'s receipt as a file, from the backend\'s export', async () => {
    const base = routed()
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (new URL(url).pathname === '/v1/audit/anchors/1/export') {
        return response(200, { id: 1, kind: 'tsa', seq: 4, chain_hash: 'h4', status: 'verified', statement: '{}', token: 'tok', tsa_cert_pem: null, signature: null, public_key: null, receipt_body: null })
      }
      return base(url, init)
    })
    vi.stubGlobal('fetch', fetch)
    const createObjectURL = vi.fn(() => 'blob:receipt')
    const revokeObjectURL = vi.fn()
    const saved = { create: URL.createObjectURL, revoke: URL.revokeObjectURL }
    Object.assign(URL, { createObjectURL, revokeObjectURL })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    renderAs('Manager')
    fireEvent.click(await screen.findByRole('button', { name: 'Download the receipt of the anchor at row 4' }))
    await waitFor(() => expect(click).toHaveBeenCalled())
    expect(new URL(String(fetch.mock.calls.find(([u]) => String(u).includes('/export'))?.[0])).searchParams.get('company_id')).toBe('4')
    expect(createObjectURL).toHaveBeenCalled()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:receipt')
    click.mockRestore()
    Object.assign(URL, { createObjectURL: saved.create, revokeObjectURL: saved.revoke })
  })

  it('lets an owner make a checkpoint from a verified anchor and set a quorum of authorities', async () => {
    const fetch = routed({
      checkpoints: { checkpoints: [{ id: 9, seq: 2, chain_hash: 'h2', anchor_id: 7, anchor_kind: 'customer_key', authority: 'ed25519:00ff', verified_rows: 2, created_by: 'human:o', created_at: '2026-12-01', state: 'unverified', problem: 'signature_invalid' }] },
      settings: { ...settings, quorum: 1, tsa_authorities: [{ url: 'https://b.example.com/', cert_sha256: 'cd'.repeat(32), added_at: '2026-12-01', retired_at: null }] },
    })
    vi.stubGlobal('fetch', fetch)
    renderAs('Owner')
    expect(await screen.findByText('its anchor no longer verifies')).toBeInTheDocument()
    // Only a verified anchor after the latest checkpoint is offered; a claim never is.
    const select = await screen.findByRole('combobox', { name: 'Make a checkpoint from a verified anchor' })
    expect(screen.getAllByRole('option').map(o => o.textContent)).toEqual(['Choose an anchor', 'Timestamp at row 4'])
    fireEvent.change(select, { target: { value: '1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Make checkpoint' }))
    await waitFor(() => expect(fetch.mock.calls.some(([u, init]) => String(u).includes('/v1/audit/checkpoints') && init?.method === 'POST')).toBe(true))
    const post = fetch.mock.calls.find(([u, init]) => String(u).includes('/v1/audit/checkpoints') && init?.method === 'POST')!
    expect(JSON.parse(post[1]!.body as string)).toEqual({ anchor_id: 1 })

    expect(screen.getByText('https://b.example.com/')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Quorum' }), { target: { value: '2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save quorum' }))
    await waitFor(() => expect(fetch.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true))
    const put = fetch.mock.calls.find(([, init]) => init?.method === 'PUT')!
    expect(JSON.parse(put[1]!.body as string)).toEqual({ quorum: 2 })
  })
})
