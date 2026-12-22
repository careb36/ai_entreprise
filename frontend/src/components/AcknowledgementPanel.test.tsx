// What an Owner accepts so that sprints run with a weaker guarantee (issue #966).
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AcknowledgementPanel } from './AcknowledgementPanel'
import { queryClient } from '../lib/queryClient'
import type { Acknowledgement, AcknowledgementState } from '../services/acknowledgements'

function response(status: number, body: unknown = {}) {
  return { ok: status < 300, status, json: async () => body } as Response
}

const row = (over: Partial<Acknowledgement> = {}): Acknowledgement => ({
  id: 1, kind: 'host_sandbox', reason: 'A trial on our own machine', recorded_by: 'Ada', recorded_at: '2026-12-01T10:00:00',
  expires_at: '2026-12-31T10:00:00', withdrawn_by: null, withdrawn_at: null, in_force: true, expires_soon: false, ...over,
})
const stateOf = (rows: Acknowledgement[], required: AcknowledgementState['required'] = ['host_sandbox']): AcknowledgementState => ({
  company_id: 4, required, missing: [], in_force: rows.filter(r => r.in_force), history: rows,
})

function show(initial: AcknowledgementState, { isOwner = true, choosingHost = false } = {}) {
  let state = initial
  const fetch = vi.fn(async (url: string, init: RequestInit = {}) => {
    const { pathname } = new URL(url)
    if (init.method === 'POST') {
      const body = JSON.parse(String(init.body))
      state = stateOf([row({ id: 9, reason: body.reason, kind: body.kind }), ...state.history], state.required)
    }
    if (init.method === 'DELETE') {
      const id = Number(pathname.split('/').pop())
      state = stateOf(state.history.map(r => r.id === id ? { ...r, in_force: false, withdrawn_by: 'Ada', withdrawn_at: '2026-12-22T00:00:00' } : r), state.required)
    }
    return response(200, state)
  })
  vi.stubGlobal('fetch', fetch)
  render(
    <QueryClientProvider client={queryClient}>
      <AcknowledgementPanel companyId={4} isOwner={isOwner} choosingHost={choosingHost} />
    </QueryClientProvider>,
  )
  return fetch
}
const sent = (fetch: ReturnType<typeof show>, method: string) => fetch.mock.calls.filter(([, init]) => init?.method === method)

describe('AcknowledgementPanel', () => {
  beforeEach(() => queryClient.clear())
  afterEach(() => { vi.unstubAllGlobals(); queryClient.clear() })

  it('lets an Owner accept the host with a reason and an end', async () => {
    const fetch = show(stateOf([]))
    const form = await screen.findByRole('form', { name: 'Accept running on the host' })
    expect(screen.getByText(/Sprints do not start until an Owner accepts this/)).toBeInTheDocument()

    fireEvent.click(within(form).getByRole('button', { name: 'Accept' }))
    const reason = within(form).getByLabelText(/Reason/)
    expect(reason).toHaveAttribute('aria-invalid', 'true')
    expect(within(form).getByRole('alert')).toHaveTextContent('at least 10 characters')
    expect(sent(fetch, 'POST')).toHaveLength(0)

    fireEvent.change(reason, { target: { value: '  A trial on our own machine ' } })
    fireEvent.change(within(form).getByLabelText('Duration'), { target: { value: '7' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Accept' }))
    expect(await screen.findByText('Accepted until December 31, 2026')).toBeInTheDocument()
    expect(JSON.parse(String(sent(fetch, 'POST')[0][1]?.body))).toEqual({ kind: 'host_sandbox', reason: 'A trial on our own machine', days: 7 })
    expect(screen.getByRole('button', { name: 'Renew' })).toBeInTheDocument()
  })

  it('withdraws every one in force after a confirmation, a renewed one included', async () => {
    const fetch = show(stateOf([row({ id: 2 }), row({ id: 1 })]))
    fireEvent.click(await screen.findByRole('button', { name: 'Withdraw' }))
    expect(sent(fetch, 'DELETE')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Yes, withdraw' }))
    expect(await screen.findByText(/Sprints do not start until/)).toBeInTheDocument()
    expect(sent(fetch, 'DELETE').map(([url]) => new URL(String(url)).pathname.split('/').pop()).sort()).toEqual(['1', '2'])
    fireEvent.click(screen.getByRole('button', { name: '2 earlier acceptances' }))
    expect(screen.getAllByText(/Withdrawn by Ada/)).toHaveLength(2)
  })

  it('warns when the backend says that it ends soon', async () => {
    show(stateOf([row({ expires_soon: true })]))
    expect(await screen.findByText('Ends soon: December 31, 2026')).toBeInTheDocument()
    expect(screen.getByText(/Renew it before that date/)).toBeInTheDocument()
  })

  it('shows anyone else what is accepted, without a form', async () => {
    show(stateOf([row()]), { isOwner: false })
    expect(await screen.findByText(/Only an Owner can accept/)).toBeInTheDocument()
    expect(screen.getByText('Reason: A trial on our own machine')).toBeInTheDocument()
    expect(screen.queryByRole('form')).not.toBeInTheDocument()
  })

  it('appears when the host is chosen before it is saved, and not when nothing needs it', async () => {
    show(stateOf([], []), { choosingHost: true })
    expect(await screen.findByText(/If you save this mode/)).toBeInTheDocument()
  })

  it('stays out of the page when nothing needs it', async () => {
    const fetch = show(stateOf([], []))
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
    expect(screen.queryByRole('region')).not.toBeInTheDocument()
  })
})
