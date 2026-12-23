import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Workflows from './Workflows'
import i18n from '../i18n'
import { queryClient } from '../lib/queryClient'
import { useAppStore } from '../store/useAppStore'
import { useAuthStore } from '../store/useAuthStore'
import type { CompanyWorkflows, WorkflowBinding, WorkflowVersion } from '../services/workflows'

function response(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

const GRAPH = {
  name: 'acme.lean', version: 1, lifecycle: 'work',
  steps: [{ key: 'produce', type: 'produce', after: [] }, { key: 'verify', type: 'verify', after: ['produce'] }],
}
const SHA = 'ab12cd34ef56aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'

function version(extra: Partial<WorkflowVersion> = {}): WorkflowVersion {
  return {
    id: 7, company_id: 4, name: 'acme.lean', version: 1, lifecycle: 'work', status: 'draft', graph_sha256: SHA,
    supersedes_id: null, created_by: 'ana@acme.test', created_at: null, activated_by: null, activated_at: null,
    deactivated_by: null, deactivated_at: null, valid: true, can_activate: true, ...extra,
  }
}

function listing(versions: WorkflowVersion[], bindings?: WorkflowBinding[]): CompanyWorkflows {
  return {
    company_id: 4, versions, delivery_tests: true, bindings_read: bindings !== undefined, step_types: [], bindings,
    builtins: [{ name: 'fabrique.default', version: 1, lifecycle: 'work', kind: null, graph: { ...GRAPH, name: 'fabrique.default' }, graph_sha256: SHA }],
  }
}

function stubApi(versions: WorkflowVersion[], overrides: Record<string, () => Response> = {}, bindings?: WorkflowBinding[]) {
  const fetch = vi.fn(async (url: string, init: RequestInit = {}) => {
    const { pathname } = new URL(url)
    const key = `${init.method ?? 'GET'} ${pathname}`
    if (overrides[key]) return overrides[key]()
    if (key === 'GET /v1/companies/4/workflows') return response(200, listing(versions, bindings))
    if (key === 'GET /v1/workflows/7') {
      return response(200, { ...versions[0], graph: GRAPH, validation: {
        valid: true, refusals: [], notes: [], delivery_tests: true, graph_sha256: SHA, computed_sha256: SHA, intact: true, can_activate: true,
      } })
    }
    if (key === 'GET /v1/auth/csrf') return response(200, { csrf_token: 'x' })
    return response(404)
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

function renderAs(role: 'Owner' | 'Manager' | 'Viewer') {
  useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: role }] })
  return render(<QueryClientProvider client={queryClient}><Workflows /></QueryClientProvider>)
}

describe('Workflows', () => {
  beforeEach(() => {
    queryClient.clear()
    useAppStore.setState({ companyId: 4 })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    useAuthStore.getState().logout()
    queryClient.clear()
  })

  it('lists the versions and the built-ins, and says nothing is bound yet', async () => {
    stubApi([version()])
    renderAs('Viewer')

    const versions = await screen.findByRole('region', { name: /Company versions/ })
    expect(within(versions).getByText('acme.lean')).toBeInTheDocument()
    expect(within(versions).getByText('Draft')).toBeInTheDocument()
    expect(within(versions).getByText('Valid')).toBeInTheDocument()
    expect(within(versions).getByText('sha256 ab12cd34ef56…')).toBeInTheDocument()
    expect(screen.getByText(/replaces the built-in of the task kind it applies to/)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Built-in workflows' })).toHaveTextContent('fabrique.default')
    // A Viewer reads: nothing to draft, validate or activate.
    expect(screen.queryByRole('button', { name: 'New workflow' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Validate' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Activate' })).not.toBeInTheDocument()
  })

  it('shows a reverted version with the numbers the platform measured, baseline beside pinned tasks', async () => {
    const numbers = { tasks: 10, rework_per_task: 0.2, blocked_rate: 0, first_attempt_rate: 0.8 }
    stubApi([version({
      status: 'reverted', result: 'reverted', can_activate: true,
      baseline: { ...numbers, sprint_ids: [1, 2] },
      measurement: { ...numbers, blocked_rate: 0.4, sprints: 2, window: 2, min_tasks: 10, reasons: ['blocked share 0.0 → 0.4 (tolerance 0.1)'] },
    })])
    renderAs('Viewer')

    const measured = await screen.findByRole('region', { name: "The board's numbers" })
    expect(screen.getByText('Reverted')).toBeInTheDocument()
    expect(within(measured).getByText('Reverted by the numbers')).toBeInTheDocument()
    expect(within(measured).getByText('Blocked share: 0 → 0.4')).toBeInTheDocument()
    expect(within(measured).getByText('10 baseline tasks, 10 pinned tasks (each side needs 10)')).toBeInTheDocument()
    expect(within(measured).getByText(/blocked share 0.0 → 0.4/)).toBeInTheDocument()
  })

  it("shows a ScrumMaster's proposal with its claim apart from the platform's numbers", async () => {
    stubApi([version({
      proposed_by: 'agent:ScrumMaster', proposal_claim: 'QA sent back nothing this sprint.',
      proposal_evidence: { sprint_id: 4, revises_version: 1, retrospective: { rework_cycles: 3 } },
    })])
    renderAs('Manager')

    const proposal = await screen.findByRole('region', { name: 'Proposed by agent:ScrumMaster at a retrospective' })
    expect(within(proposal).getByText(/Sprint 4/)).toBeInTheDocument()
    expect(within(proposal).getByText("Why (the agent's claim): QA sent back nothing this sprint.")).toBeInTheDocument()
    expect(within(proposal).getByText("The sprint's numbers (observed): rework_cycles 3")).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Activate' })).not.toBeInTheDocument()
  })

  it('lets a Manager validate but leaves activation to an Owner', async () => {
    const fetch = stubApi([version()], {
      'POST /v1/workflows/7/validate': () => response(200, {
        id: 7, status: 'draft', valid: false, refusals: [{ reason: 'required_missing', step: null, detail: 'verify is required' }],
        notes: [], delivery_tests: true, graph_sha256: SHA, computed_sha256: SHA, intact: true, can_activate: false,
      }),
    })
    renderAs('Manager')

    fireEvent.click(await screen.findByRole('button', { name: 'Validate' }))
    expect(await screen.findByText('required_missing')).toBeInTheDocument()
    expect(screen.getByText('verify is required')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Activate' })).not.toBeInTheDocument()
    expect(screen.getByText('Only an Owner can activate this version.')).toBeInTheDocument()
    expect(fetch.mock.calls.some(([url, init]) => String(url).endsWith('/v1/workflows/7/validate') && init?.method === 'POST')).toBe(true)
  })

  it('names what the task worker cannot run yet, with the slice that brings it', async () => {
    stubApi([version({ can_activate: false })], {
      'POST /v1/workflows/7/validate': () => response(200, {
        valid: true, refusals: [], notes: [], delivery_tests: true, graph_sha256: SHA, computed_sha256: SHA, intact: true,
        engine: { applies: true, runs: false, refusals: [{ reason: 'engine_limits', step: null, detail: 'budgets are not applied yet', slice: 5 }] },
        can_activate: false,
      }),
    })
    renderAs('Owner')

    fireEvent.click(await screen.findByRole('button', { name: 'Validate' }))
    const engine = await screen.findByRole('list', { name: /What the task worker cannot run yet/ })
    expect(engine).toHaveTextContent('engine_limits')
    expect(engine).toHaveTextContent('(comes with slice 5)')
    expect(screen.queryByRole('button', { name: 'Activate' })).not.toBeInTheDocument()
  })

  it('shows the validator refusals the server sends back when an Owner activates', async () => {
    stubApi([version()], {
      'POST /v1/workflows/7/activate': () => response(409, { detail: {
        code: 'workflow_invalid', message: 'the validator refuses this version',
        reason: 'workflow_invalid', detail: 'the validator refuses this version',
        refusals: [
          { reason: 'before_verify', step: 'qa', detail: 'x', code: 'workflow_before_verify', params: { step: 'qa', other: 'make' } },
          { reason: 'newer', step: null, detail: 'said by a newer server', code: 'newer', params: {} },
        ],
      } }),
    })
    renderAs('Owner')

    fireEvent.click(await screen.findByRole('button', { name: 'Activate' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The validator refuses this version, so it cannot be activated.')
    expect(alert).toHaveTextContent('qa would use the work of make before it is verified')
    expect(alert).toHaveTextContent('said by a newer server')
  })

  it('opens a version with its steps and the locked guard, and drafts from JSON', async () => {
    const fetch = stubApi([version({ status: 'active', can_activate: false })], {
      'POST /v1/companies/4/workflows': () => response(201, version({ id: 8, name: 'acme.next' })),
    })
    renderAs('Manager')

    fireEvent.click(await screen.findByRole('button', { name: 'acme.lean' }))
    const steps = await screen.findByRole('list', { name: /Steps of this definition/ })
    expect(steps).toHaveTextContent('Terminal guard')
    expect(steps).toHaveTextContent('after produce')
    expect(within(steps).getAllByText('Required')).toHaveLength(2)

    fireEvent.click(screen.getByRole('button', { name: 'New workflow' }))
    const editor = screen.getByLabelText(/Definition \(JSON\)/)
    fireEvent.change(editor, { target: { value: '{ not json' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save as draft' }))
    expect(await screen.findByText('This is not valid JSON.')).toBeInTheDocument()

    fireEvent.change(editor, { target: { value: JSON.stringify({ name: 'acme.next', lifecycle: 'work', steps: [] }) } })
    fireEvent.click(screen.getByRole('button', { name: 'Save as draft' }))
    await waitFor(() => expect(screen.queryByLabelText(/Definition \(JSON\)/)).not.toBeInTheDocument())
    const post = fetch.mock.calls.find(([url, init]) => String(url).endsWith('/v1/companies/4/workflows') && init?.method === 'POST')
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ definition: { name: 'acme.next', lifecycle: 'work', steps: [] } })
  })

  it.each([
    ['en', 'Save as draft', 'The lifecycle must be one of work, after_done, sprint_close.'],
    ['es', 'Guardar como borrador', 'El ciclo de vida debe ser uno de work, after_done, sprint_close.'],
  ])('names the lifecycle when a definition is refused for it alone (%s)', async (language, save, words) => {
    const said = 'one of work, after_done, sprint_close'
    stubApi([], {
      'POST /v1/companies/4/workflows': () => response(422, { detail: {
        code: 'workflow_lifecycle', lifecycles: ['work', 'after_done', 'sprint_close'], message: said,
        reason: 'lifecycle_invalid', detail: said,
      } }),
    })
    renderAs('Manager')
    fireEvent.click(await screen.findByRole('button', { name: 'New workflow' }))
    fireEvent.change(screen.getByLabelText(/Definition \(JSON\)/), { target: { value: '{"name":"acme.next","lifecycle":"daily"}' } })
    try {
      // The words are chosen when the answer arrives.
      await act(() => i18n.changeLanguage(language))
      fireEvent.click(screen.getByRole('button', { name: save }))
      expect(await screen.findByRole('alert')).toHaveTextContent(words)
    } finally {
      await act(() => i18n.changeLanguage('en'))
    }
  })

  it('lets only an Owner bind a workflow to a column and shows the server refusal', async () => {
    const bound: WorkflowBinding = {
      id: 3, company_id: 4, point: 'todo', board_column_id: null, column_label: null, kind: 'chore',
      workflow_name: 'acme.lean', in_force: true, active_version: 1, created_by: 'ana@acme.test', created_at: null,
    }
    const fetch = stubApi([version({ status: 'active', can_activate: false })], {
      'POST /v1/companies/4/workflow_bindings': () => response(409, { detail: { code: 'binding_taken', message: 'bound', reason: 'binding_taken', detail: 'bound' } }),
    }, [bound])
    renderAs('Owner')

    const panel = await screen.findByRole('region', { name: /Bindings/ })
    expect(panel).toHaveTextContent('To do (its own column)')
    expect(panel).toHaveTextContent('In force: version 1')
    fireEvent.change(within(panel).getByLabelText(/Task kind/), { target: { value: 'chore' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'Bind' }))
    expect(await within(panel).findByRole('alert')).toHaveTextContent('This column and task kind already have a binding.')
    const post = fetch.mock.calls.find(([url, init]) => String(url).endsWith('/v1/companies/4/workflow_bindings') && init?.method === 'POST')
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ point: 'todo', workflow_name: 'acme.lean', board_column_id: null, kind: 'chore' })
  })

  it('binds a sprint workflow to the sprint close, with no column and no kind (slice 8)', async () => {
    const sprint = version({ id: 8, name: 'acme.sprint', lifecycle: 'sprint_close', status: 'active', can_activate: false })
    const closing: WorkflowBinding = {
      id: 5, company_id: 4, point: 'sprint_close', board_column_id: null, column_label: null, kind: null,
      workflow_name: 'acme.sprint', in_force: true, active_version: 1, created_by: 'ana@acme.test', created_at: null,
    }
    const fetch = stubApi([version({ status: 'active', can_activate: false }), sprint], {
      'POST /v1/companies/4/workflow_bindings': () => response(201, closing),
    }, [closing])
    renderAs('Owner')

    const panel = await screen.findByRole('region', { name: /Bindings/ })
    expect(panel).toHaveTextContent('Sprint close')
    fireEvent.change(within(panel).getByLabelText(/Binding point/), { target: { value: 'sprint_close' } })
    expect(within(panel).queryByLabelText(/Task kind/)).not.toBeInTheDocument()
    expect(within(panel).queryByLabelText(/^Column/)).not.toBeInTheDocument()
    fireEvent.click(within(panel).getByRole('button', { name: 'Bind' }))
    await waitFor(() => expect(fetch.mock.calls.some(([url, init]) => String(url).endsWith('/workflow_bindings') && init?.method === 'POST')).toBe(true))
    const post = fetch.mock.calls.find(([url, init]) => String(url).endsWith('/v1/companies/4/workflow_bindings') && init?.method === 'POST')
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ point: 'sprint_close', workflow_name: 'acme.sprint', board_column_id: null, kind: null })
  })

  it('shows a Viewer the bindings without a way to change them', async () => {
    stubApi([version({ status: 'active', can_activate: false })], {}, [])
    renderAs('Viewer')

    const panel = await screen.findByRole('region', { name: /Bindings/ })
    expect(panel).toHaveTextContent('No binding yet.')
    expect(panel).toHaveTextContent('Only an Owner binds or unbinds a workflow.')
    expect(within(panel).queryByRole('button', { name: 'Bind' })).not.toBeInTheDocument()
  })
})
