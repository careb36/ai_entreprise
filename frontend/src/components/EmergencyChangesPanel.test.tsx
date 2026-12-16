import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import EmergencyChangesPanel from './EmergencyChangesPanel'
import AccessReviewPanel from './AccessReviewPanel'
import SodPolicyPanel from './SodPolicyPanel'
import { AccessReviewReminderNotice, InboxEmergencies } from './DutiesInbox'
import { queryClient } from '../lib/queryClient'
import { useAuthStore } from '../store/useAuthStore'
import type { EmergencyChange } from '../services/api'

function response(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const pending: EmergencyChange = {
  id: 5,
  action: 'accept_held_delivery',
  subject: { kind: 'task', id: 9, label: 'Encrypt stored credentials' },
  reason: 'Checkout is down <b>for everyone</b>',
  requesters: [{ user_id: 11, label: 'Ana', why: 'started the sprint' }],
  declared_by: { user_id: 11, label: 'Ana' },
  declared_at: '2026-12-07T10:00:00',
  deadline: '2026-12-10T10:00:00',
  state: 'pending',
  violation: false,
  on_time: null,
  approved_by: null,
  approved_at: null,
  approval_note: null,
}

const late: EmergencyChange = {
  ...pending,
  id: 6,
  action: 'release',
  subject: { kind: 'agent_run', id: 4 },
  state: 'approved',
  violation: true,
  on_time: false,
  approved_by: { user_id: 12, label: 'Bruno' },
  approved_at: '2026-12-11T10:00:00',
  approval_note: 'Checked the diff',
}

const report = {
  company_id: 4,
  mode: 'high_risk',
  summary: { separated: 0, exception: 0, emergency: 1, violation: 1, unattributed: 0, not_a_person: 0 },
  approvals: [],
  violations: [],
  refusals: [],
  emergencies: [pending, late],
  emergency_counts: { pending: 1, approved: 1, overdue: 0, late: 1, violations: 1, used: 2, cap: 3, window_days: 30, deadline_hours: 72 },
  matrix: { duties: [], members: [], roles: [], agents: [] },
}

function renderWith(node: React.ReactNode) {
  useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: 'Owner', effective_role: 'Owner' }] })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={queryClient}>{node}</QueryClientProvider>
    </MemoryRouter>,
  )
}

const posts = (fetch: ReturnType<typeof vi.fn>) => fetch.mock.calls.filter(c => (c[1] as RequestInit | undefined)?.method === 'POST')

describe('emergency changes (issue #831)', () => {
  beforeEach(() => queryClient.clear())
  afterEach(() => {
    vi.unstubAllGlobals()
    useAuthStore.getState().logout()
    queryClient.clear()
  })

  it('lists each with its state, its reason as text and the cap in use', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response(200, report)))
    renderWith(<EmergencyChangesPanel companyId={4} canApprove />)
    const panel = await screen.findByRole('region', { name: /Emergency changes/ })
    expect(within(panel).getByRole('status')).toHaveTextContent('2 of 3 used in the last 30 days · 1 pending · 0 overdue · 72 hours to approve each one')
    const [first, second] = within(panel).getAllByRole('listitem')
    expect(within(first).getByText('Pending')).toBeInTheDocument()
    expect(within(first).getByText('Encrypt stored credentials')).toBeInTheDocument()
    // A person's words: shown as text, never as markup.
    expect(within(first).getByText('Checkout is down <b>for everyone</b>')).toBeInTheDocument()
    expect(first.querySelector('b')).toBeNull()
    expect(within(second).getByText('Approved · late')).toBeInTheDocument()
    expect(within(second).getByText('Run #4')).toBeInTheDocument()
    expect(within(second).getByText(/Approved by Bruno/)).toHaveTextContent('Checked the diff')
    // An approved one has nothing left to approve.
    expect(within(second).queryByRole('button', { name: 'Approve after the fact' })).not.toBeInTheDocument()
  })

  it("sends another person's approval with a note, and shows the backend's refusal", async () => {
    const fetch = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'POST') return response(403, { detail: 'Segregation of duties: you declared the emergency, so another person approves it.' })
      return response(200, report)
    })
    vi.stubGlobal('fetch', fetch)
    renderWith(<EmergencyChangesPanel companyId={4} canApprove />)
    const form = await screen.findByRole('form', { name: 'Approve the emergency change on Encrypt stored credentials' })
    fireEvent.change(within(form).getByLabelText('Note (optional)'), { target: { value: ' Looked at it ' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Approve after the fact' }))
    expect(await within(form).findByRole('alert')).toHaveTextContent('you declared the emergency')
    const [url, init] = posts(fetch)[0]
    expect(String(url)).toContain('/v1/companies/4/sod/emergencies/5/approve')
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ note: 'Looked at it' })
  })

  it('offers no approval where the viewer cannot approve', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response(200, report)))
    renderWith(<EmergencyChangesPanel companyId={4} canApprove={false} />)
    await screen.findByRole('region', { name: /Emergency changes/ })
    expect(screen.queryByRole('button', { name: 'Approve after the fact' })).not.toBeInTheDocument()
  })

  it('shows the open ones beside the access review', async () => {
    const listing = {
      company_id: 4,
      schedule: { due_at: null, state: 'due', grace_days: 14, interval_days: 90, inactive_days: 90, last_completed_at: null, last_on_time: null },
      members: [], tokens: [], history: [], emergencies: [pending],
    }
    vi.stubGlobal('fetch', vi.fn(async () => response(200, listing)))
    renderWith(<AccessReviewPanel companyId={4} />)
    const list = await screen.findByRole('list', { name: '1 emergency change waiting for another person' })
    expect(within(list).getByText('Encrypt stored credentials')).toBeInTheDocument()
    expect(within(list).getByText('declared by Ana')).toBeInTheDocument()
  })

  it('lets the owner set the cap and the deadline in the policy', async () => {
    const policy = {
      company_id: 4, mode: 'high_risk', modes: ['off', 'high_risk', 'all'], high_risk_actions: [], all_actions: [],
      solo_exception: false, solo_reason: null, solo_granted_by: null, solo_granted_at: null, solo_eligible: false,
      solo_in_force: false, approvers: 2, review_interval_days: 90, inactive_days: 90, emergency_cap: 3,
      emergency_deadline_hours: 72, updated_by: null, updated_at: null,
    }
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => response(200, policy))
    vi.stubGlobal('fetch', fetch)
    renderWith(<SodPolicyPanel companyId={4} />)
    fireEvent.change(await screen.findByLabelText('Emergency changes per 30 days (0 turns them off)'), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText('Hours to approve an emergency change after the fact'), { target: { value: '24' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await vi.waitFor(() => expect(fetch.mock.calls.some(c => (c[1] as RequestInit | undefined)?.method === 'PUT')).toBe(true))
    const [, init] = fetch.mock.calls.find(c => (c[1] as RequestInit | undefined)?.method === 'PUT')!
    expect(JSON.parse(String((init as RequestInit).body))).toMatchObject({ emergency_cap: 1, emergency_deadline_hours: 24 })
  })

  it('reminds of a missed access review as an alert and a due one as a note', () => {
    const { unmount } = renderWith(<AccessReviewReminderNotice reminder={{ state: 'missed', due_at: '2026-10-01T00:00:00', grace_days: 14, last_completed_at: null }} />)
    expect(screen.getByRole('alert')).toHaveTextContent(/was missed/)
    expect(screen.getByRole('link', { name: 'Open Duties and access' })).toHaveAttribute('href', '/company/duties')
    unmount()
    renderWith(<AccessReviewReminderNotice reminder={{ state: 'due', due_at: null, grace_days: 14, last_completed_at: null }} />)
    expect(screen.getByRole('status')).toHaveTextContent(/The access review is due \(now\)/)
  })

  it('lists the inbox emergencies, or nothing when none waits', () => {
    const { container, unmount } = renderWith(<InboxEmergencies companyId={4} rows={[]} canApprove />)
    expect(container).toBeEmptyDOMElement()
    unmount()
    renderWith(<InboxEmergencies companyId={4} rows={[pending]} canApprove />)
    expect(screen.getByRole('heading', { name: /Emergency changes waiting for another person's approval/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve after the fact' })).toBeInTheDocument()
  })
})
