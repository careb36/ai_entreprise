import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TaskWorkflow } from './TaskWorkflow'
import { queryClient } from '../lib/queryClient'
import type { TaskWorkflow as Projection, WorkflowStep } from '../services/workflows'

function response(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

function step(key: string, type: string, extra: Partial<WorkflowStep> = {}): WorkflowStep {
  return {
    key, type, after: [], config: {}, ready_set: 0, actor: 'role', may_decide: 'nothing', locked: false,
    produces: [], state: 'pending', event_ids: [], run_ids: [], verification_ids: [], ...extra,
  }
}

function projection(extra: Partial<Projection> = {}): Projection {
  return {
    task_id: 12,
    status: 'in_review',
    source: 'builtin',
    resolved_from: 'builtin_default',
    binding: { point: 'todo', column: null, kind: null },
    definition: { name: 'fabrique.default', version: 1, lifecycle: 'work', steps: [] },
    definition_sha256: 'e8ec539dd4c1aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    validation: { valid: true, refusals: [], notes: [] },
    delivery_tests: true,
    pinned: null,
    record_source: 'events',
    attempt: { number: 1, open: true },
    limits: { rework: 3, rework_source: 'deployment', rework_counting: 'shared', review_failures: 3, ceiling: 5 },
    used: { reworks: 1, review_failures: 0 },
    has_review: true,
    steps: [
      step('produce', 'produce', {
        state: 'done', event_ids: [5, 7], run_ids: [40],
        produces: [{ item: 'files', nature: 'claim' }, { item: 'tool_calls', nature: 'observation' }],
      }),
      step('verify', 'verify', { state: 'done', locked: true, verdict: 'verified', verification_ids: [9], run_ids: [40] }),
      step('qa', 'review', { state: 'running', reviewer: 'QA' }),
    ],
    guard: {
      state: 'waiting', decision: 'wait', reasons: ['review_pending'], verdict: 'verified',
      hold_reasons: ['autonomy level 1: every approved task waits for a person'], hold_source: 'hold_check',
    },
    ...extra,
  }
}

function renderPanel() {
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter><TaskWorkflow taskId={12} /></MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('TaskWorkflow', () => {
  beforeEach(() => queryClient.clear())
  afterEach(() => {
    vi.unstubAllGlobals()
    queryClient.clear()
  })

  it('reads nothing until opened, then shows the built-in, its steps and the guard', async () => {
    const fetch = vi.fn(async (_url: string) => response(200, projection()))
    vi.stubGlobal('fetch', fetch)
    renderPanel()
    expect(fetch).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))

    expect(await screen.findByText('fabrique.default')).toBeInTheDocument()
    expect(String(fetch.mock.calls[0]?.[0])).toContain('/v1/tasks/12/workflow')
    expect(screen.getByText('Built-in')).toBeInTheDocument()
    expect(screen.getByText(/the loop as it runs today/)).toBeInTheDocument()
    expect(screen.getByText('sha256 e8ec539dd4c1…')).toBeInTheDocument()

    const steps = screen.getByRole('list', { name: 'Steps of this workflow, in the order they run' })
    expect(within(steps).getByText('Produce')).toBeInTheDocument()
    expect(within(steps).getAllByRole('link', { name: 'run 40' })[0]).toHaveAttribute('href', '/evidence/40')
    expect(within(steps).getByText('verification 9')).toBeInTheDocument()
    expect(within(steps).getByText('events #5, #7')).toBeInTheDocument()
    expect(within(steps).getByText('Verdict: verified')).toBeInTheDocument()
    expect(within(steps).getByText('by QA')).toBeInTheDocument()
    expect(within(steps).getByText('In progress')).toBeInTheDocument()
    // verify and the guard are locked rows.
    expect(within(steps).getAllByText('Required')).toHaveLength(2)

    // The guard's reason and the hold check's own words.
    expect(within(steps).getByText('Terminal guard')).toBeInTheDocument()
    expect(within(steps).getByText('Waits for the steps before it')).toBeInTheDocument()
    expect(within(steps).getByText('The review has not given its verdict yet.')).toBeInTheDocument()
    expect(within(steps).getByText(/as the review stage's hold check says/)).toBeInTheDocument()
    expect(within(steps).getByText('autonomy level 1: every approved task waits for a person')).toBeInTheDocument()

    // The budgets the loop applies, with what the task used.
    expect(screen.getByText('1 of 3')).toBeInTheDocument()
    expect(screen.getByText(/the deployment's limit/)).toBeInTheDocument()
  })

  it('shows the after-done workflow bound to Done and each step\'s recorded outcome (slice 8)', async () => {
    const after_done: Projection['after_done'] = {
      applies: { binding_id: 2, kind: null, definition_id: 6, name: 'acme.after', version: 2, graph_sha256: 'f'.repeat(64) },
      runs: [{
        id: 9, lifecycle: 'after_done', name: 'acme.after', version: 2, graph_sha256: 'f'.repeat(64), intact: true,
        state: 'done', reason: null, started_at: null, ended_at: null,
        steps: [
          { key: 'publish', type: 'publish', after: [], state: 'done', outcome: { outcome: 'not_published', reason: 'forge_disabled' } },
          { key: 'ping', type: 'notify', after: ['publish'], state: 'done', outcome: { outcome: 'notified' } },
        ],
      }],
    }
    vi.stubGlobal('fetch', vi.fn(async () => response(200, projection({ after_done }))))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    const section = await screen.findByRole('region', { name: 'After done' })
    expect(section).toHaveTextContent('Runs acme.after, version 2, bound by an Owner.')
    expect(section).toHaveTextContent('recorded: not_published')
    expect(section).toHaveTextContent('forge_disabled')
    expect(section).toHaveTextContent('recorded: notified')
  })

  it('says nothing runs after done when no workflow is bound there', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response(200, projection({ after_done: { applies: null, runs: [] } }))))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText(/closing this task runs nothing more/)).toBeInTheDocument()
  })

  it('keeps claims apart from observations in what a step produces', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response(200, projection())))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    const produced = (await screen.findAllByRole('list', { name: 'What this step produces' }))[0]
    const files = within(produced).getByText('files').closest('li')
    const calls = within(produced).getByText('tool_calls').closest('li')
    expect(files).toHaveClass('border-dashed')
    expect(files).toHaveTextContent('(claim)')
    expect(calls).not.toHaveClass('border-dashed')
    expect(calls).toHaveTextContent('(observation)')
  })

  it('says when no reviewer reads the work and when a person must accept a recorded hold', async () => {
    const body = projection({
      has_review: false,
      resolved_from: 'builtin_kind',
      binding: { point: 'todo', column: null, kind: 'acceptance_tests' },
      guard: {
        state: 'needs_person', decision: 'person', reasons: ['person_must_accept'],
        hold_reasons: ['High-risk delivery approved by QA (auth: src/auth.py).'], hold_source: 'recorded',
      },
    })
    vi.stubGlobal('fetch', vi.fn(async () => response(200, body)))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText(/No reviewer reads this work/)).toBeInTheDocument()
    expect(screen.getByText(/built-in for acceptance_tests tasks/)).toBeInTheDocument()
    expect(screen.getByText('A person must accept')).toBeInTheDocument()
    expect(screen.getByText('Why a person must accept, as recorded:')).toBeInTheDocument()
    expect(screen.getByText('High-risk delivery approved by QA (auth: src/auth.py).')).toBeInTheDocument()
  })

  it('shows the company version a task pinned, and says when its check fails', async () => {
    const pinned = {
      definition_id: 3, name: 'acme.default', version: 2, graph_sha256: 'e8ec539dd4c1', run_id: 8,
      state: 'running' as const, started_at: '2026-12-16T10:00:00', check: { runs: false, reason: 'digest_mismatch' },
    }
    vi.stubGlobal('fetch', vi.fn(async () => response(200, projection({ source: 'stored', resolved_from: 'pinned', pinned }))))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText('Company version')).toBeInTheDocument()
    expect(screen.getByText(/pinned when it started/)).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('digest_mismatch')
  })

  it('says who an approve step lets accept, and whether it asks every time', async () => {
    const body = projection({
      steps: [
        step('accept', 'approve', { config: { when: 'always', approver: 'person_only' } }),
        step('late', 'approve', { config: { when: 'guard', approver: ['accept_high_risk'] } }),
      ],
    })
    vi.stubGlobal('fetch', vi.fn(async () => response(200, body)))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText(/Every delivery waits for acceptance\. Only a person accepts/)).toBeInTheDocument()
    expect(screen.getByText(/Manager agent under accept_high_risk/)).toBeInTheDocument()
  })

  it('says who produces: the model or a console producer, or a console producer required (slice 9)', async () => {
    const body = projection({
      steps: [
        step('produce', 'produce', { config: { producer: 'llm' } }),
        step('cli', 'produce', { config: { producer: 'console' } }),
      ],
    })
    vi.stubGlobal('fetch', vi.fn(async () => response(200, body)))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText(/Produced by the model, or by the console producer/)).toBeInTheDocument()
    expect(screen.getByText(/Requires the console producer .* the model does not produce it/)).toBeInTheDocument()
  })

  it('shows what each source spent when the workflow counts rework per source', async () => {
    const body = projection({
      limits: { rework: 2, rework_source: 'workflow', rework_counting: 'per_source', review_failures: 3, ceiling: 5 },
      used: { reworks: 2, review_failures: 0, reworks_by_source: { Verifier: 1, QA: 1 } },
      steps: [step('ping', 'notify', { state: 'done', event_ids: [14] })],
    })
    vi.stubGlobal('fetch', vi.fn(async () => response(200, body)))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText(/Verifier: 1 of 2 · QA: 1 of 2/)).toBeInTheDocument()
    expect(screen.getByText(/a budget per source/)).toBeInTheDocument()
    expect(screen.getByText('Notify')).toBeInTheDocument()
  })

  it('shows each branch of reviews side by side with its own verdict', async () => {
    const body = projection({
      steps: [
        step('qa', 'review', { ready_set: 3, state: 'done', reviewer: 'QA', verdict: 'approved' }),
        step('arch', 'review', { ready_set: 3, state: 'sent_back', reviewer: 'Architect', verdict: 'needs_work' }),
        step('accept', 'approve', { ready_set: 4 }),
      ],
    })
    vi.stubGlobal('fetch', vi.fn(async () => response(200, body)))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText(/Reviews side by side with arch:/)).toBeInTheDocument()
    expect(screen.getByText(/Reviews side by side with qa:/)).toBeInTheDocument()
    expect(screen.getByText('Verdict: approved')).toBeInTheDocument()
    expect(screen.getByText('Verdict: needs_work')).toBeInTheDocument()
  })

  it('shows a load error with a retry', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => response(404, { detail: 'Task not found' })))
    renderPanel()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText(/Could not load the workflow/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument()
  })
})
