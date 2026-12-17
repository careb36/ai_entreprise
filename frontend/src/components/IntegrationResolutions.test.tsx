import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import i18n from 'i18next'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { IntegrationResolutions } from './IntegrationResolutions'
import { ConflictMetrics } from './ConflictMetrics'
import { conflictMetricsApi, type ConflictMetrics as Metrics } from '../services/conflictMetrics'
import type { IntegrationHistoryEntry } from '../services/integration'
import { queryClient } from '../lib/queryClient'
import { useAuthStore } from '../store/useAuthStore'

const history: IntegrationHistoryEntry[] = [
  {
    id: 8, status: 'checks_failed', trigger: 'sprint_closed', commit: 'f'.repeat(40), created_at: '', resolutions: [],
    checks: [
      { check: 'tests', folder: '', command: 'npm test', exit_code: 0, outcome: 'pass', observation: '`npm test` exited 0' },
      { check: 'typecheck', folder: 'web', command: 'tsc --noEmit', exit_code: 2, outcome: 'refuted', observation: 'error TS6133 in page.tsx' },
    ],
  },
  {
    id: 7, status: 'conflict', trigger: 'sprint_closed', commit: null, created_at: '',
    resolutions: [
      {
        resolver: 'DevOps (model-a)', branch: 'fabrique/task-19', task_id: 19, files: ['page.tsx'],
        status: 'checks_failed',
        observed: { commit: null, problems: ['lost lines'], file_checks: [{ path: 'page.tsx', ok: false, problems: ['a line THEIRS added is gone'] }] },
      },
      {
        resolver: 'DevOps (model-a)', branch: 'fabrique/task-19', task_id: 19, files: ['page.tsx'],
        status: 'committed',
        observed: { commit: 'abcdef1234567890', problems: [], file_checks: [{ path: 'page.tsx', ok: true, problems: [] }] },
      },
    ],
  },
  {
    id: 6, status: 'conflict', trigger: 'manual', commit: null, created_at: '',
    resolutions: [{ resolver: 'DevOps (model-a)', branch: 'fabrique/task-20', task_id: 20, files: ['a.py'], status: 'refused', reason: 'the resolver refused: both rewrite it' }],
  },
]

const metrics: Metrics = {
  company_id: 4,
  measured_from: 'sprint_integrations',
  sprints_integrated: 4,
  conflicts: 5,
  conflicts_per_sprint: 1.25,
  resolved_without_person: 3,
  resolved_without_person_share: 0.6,
  deterministic_resolutions: 1,
  agent_attempts: { committed: 2, refused: 1, unusable: 0, failed: 0, checks_failed: 1 },
  agent_resolutions: { committed: 2, held: 1, kept: 1, awaiting: 0, held_share: 0.5 },
  reverted: { reverted: 1, in_history: 3, unobserved: 1, share: 0.25 },
  per_sprint: [],
}

describe('DevOps conflict resolutions on the sprint integration', () => {
  it('shows each attempt, the claim note and what the daemon observed', () => {
    render(<IntegrationResolutions history={history} />)
    const section = screen.getByRole('region', { name: i18n.t('conflictResolution.title') })
    expect(within(section).getByText(i18n.t('conflictResolution.claimNote'))).toBeInTheDocument()
    expect(within(section).getByText(i18n.t('conflictResolution.status.committed'))).toBeInTheDocument()
    expect(within(section).getByText(i18n.t('conflictResolution.status.refused'))).toBeInTheDocument()
    // The refusal's reason is shown, and nothing was checked for it.
    expect(within(section).getByText('the resolver refused: both rewrite it')).toBeInTheDocument()
    expect(within(section).getByText(i18n.t('conflictResolution.notChecked'))).toBeInTheDocument()
    // The committed one names its short commit; the failed one its per-file problem.
    expect(within(section).getByText('abcdef1')).toBeInTheDocument()
    expect(within(section).getByText('a line THEIRS added is gone')).toBeInTheDocument()
    expect(within(section).getAllByRole('list', { name: i18n.t('conflictResolution.fileChecks') })).toHaveLength(2)
    // Integration 8 has no attempt and is not shown.
    expect(within(section).queryByText(i18n.t('conflictResolution.onIntegration', { id: 8, status: i18n.t('integrationReview.status.checks_failed') }))).not.toBeInTheDocument()
  })

  it('shows the checks on the merged tree after a committed resolution, observed', () => {
    render(<IntegrationResolutions history={history} />)
    // Integration 7's committed resolution: integration 8 ran on its merged tree.
    const checks = screen.getByRole('list', { name: i18n.t('conflictResolution.mergedChecks', { id: 8 }) })
    expect(within(checks).getByText(i18n.t('conflictResolution.check.typecheck'))).toBeInTheDocument()
    expect(within(checks).getByText(i18n.t('conflictResolution.checkOutcome.refuted'))).toBeInTheDocument()
    expect(within(checks).getByText('error TS6133 in page.tsx')).toBeInTheDocument()
    expect(within(checks).getByText('web/')).toBeInTheDocument()
    // Integration 6 had no committed resolution: no merged-tree checks under it.
    expect(screen.getAllByText(i18n.t('conflictResolution.mergedChecks', { id: 8 }))).toHaveLength(1)
  })

  it('says when no integration ran on the merged tree yet', () => {
    render(<IntegrationResolutions history={history.slice(1)} />)
    expect(screen.getByText(i18n.t('conflictResolution.mergedChecksPending'))).toBeInTheDocument()
  })

  it('shows a held proposal apart from what the daemon measured', () => {
    const drop = { side: 'theirs' as const, line: 'wide = True', reason: 'side replaces it' }
    const held: IntegrationHistoryEntry = {
      id: 9, status: 'conflict', trigger: 'sprint_closed', commit: null, created_at: '',
      resolutions: [{
        resolver: 'DevOps (model-a)', branch: 'fabrique/task-2', task_id: 2, files: ['page.py'],
        status: 'needs_person',
        claim: { files: [{ path: 'page.py', regions: ['side = True\n', null] }], drops: [{ path: 'page.py', ...drop }], truncated: true },
        observed: {
          commit: null, held: true, problems: [],
          file_checks: [{
            path: 'page.py', ok: true, problems: [], outside_unchanged: true,
            tests: { required: 3, kept: 3, missing: [] }, dropped: [drop],
          }],
        },
      }],
    }
    render(<IntegrationResolutions history={[held]} />)
    expect(screen.getByText(i18n.t('conflictResolution.status.needs_person'))).toBeInTheDocument()
    expect(screen.getByText(i18n.t('conflictResolution.held'))).toBeInTheDocument()
    // The claim: each region's proposed text, one too long to keep, the named drop and its reason.
    expect(screen.getByText(i18n.t('conflictResolution.claimTitle'))).toBeInTheDocument()
    expect(screen.getByText(i18n.t('conflictResolution.regionNotKept'))).toBeInTheDocument()
    const named = screen.getByRole('list', { name: i18n.t('conflictResolution.namedDrops') })
    expect(within(named).getByText(/side replaces it/)).toBeInTheDocument()
    // The observation: the rest is git's merge, the tests kept, the line seen dropped.
    expect(screen.getByText(new RegExp(i18n.t('conflictResolution.testsKept', { kept: 3, required: 3 })))).toBeInTheDocument()
    const seen = screen.getByRole('list', { name: i18n.t('conflictResolution.observedDrops') })
    expect(within(seen).getByText('wide = True')).toBeInTheDocument()
  })

  it('says when the daemon could not count the tests', () => {
    const entry: IntegrationHistoryEntry = {
      id: 10, status: 'conflict', trigger: 'sprint_closed', commit: null, created_at: '',
      resolutions: [{
        resolver: 'DevOps (model-a)', branch: 'fabrique/task-3', task_id: 3, files: ['a.test.ts'],
        status: 'checks_failed',
        observed: {
          commit: null, problems: [],
          file_checks: [{
            path: 'a.test.ts', ok: false, problems: ['the tests could not be counted: an unterminated string'],
            outside_unchanged: true, tests: { required: null, kept: null, missing: [], unverifiable: 'an unterminated string' },
          }],
        },
      }],
    }
    render(<IntegrationResolutions history={[entry]} />)
    expect(screen.getByText(new RegExp(i18n.t('conflictResolution.testsUnverifiable')))).toBeInTheDocument()
    expect(screen.queryByText(/null/)).not.toBeInTheDocument()
  })

  it('shows nothing without an attempt', () => {
    const { container } = render(<IntegrationResolutions history={[history[0]]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

const heldDrop = { side: 'theirs' as const, line: 'wide = True', reason: 'side replaces it' }
const heldAttempt = {
  resolver: 'DevOps (model-a)', branch: 'fabrique/task-2', task_id: 2, files: ['page.py'],
  status: 'needs_person',
  claim: { files: [{ path: 'page.py', regions: ['side = True\n'] }], drops: [{ path: 'page.py', ...heldDrop }], truncated: false },
  observed: { commit: null, held: true, problems: [], file_checks: [{ path: 'page.py', ok: true, problems: [], dropped: [heldDrop] }] },
}
const heldRow: IntegrationHistoryEntry = {
  id: 11, status: 'conflict', trigger: 'sprint_closed', commit: null, created_at: '', resolutions: [heldAttempt],
}

function respond(status: number, body: unknown = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response
}

function renderHeld(history: IntegrationHistoryEntry[], canAccept = true) {
  useAuthStore.setState({ expiresAt: Date.now() + 60_000, memberships: [{ company_id: 4, human_role: 'Manager' }] })
  return render(
    <QueryClientProvider client={queryClient}>
      <IntegrationResolutions history={history} sprintId={3} canAccept={canAccept} />
    </QueryClientProvider>,
  )
}

describe('accepting a held resolution (issue #781)', () => {
  beforeEach(() => queryClient.clear())
  afterEach(() => {
    queryClient.clear()
    vi.unstubAllGlobals()
  })

  it('offers a Manager one click beside the claim and the observations', async () => {
    const accepted = {
      status: 'committed', by: 'Ana', by_user_id: 2, at: '', sod: 'separated',
      observed: { commit: 'd'.repeat(40), problems: [], file_checks: [] },
    }
    const fetch = vi.fn(async () => respond(201, { accepted, integration: { id: 12, status: 'tests_passed' } }))
    vi.stubGlobal('fetch', fetch)
    renderHeld([heldRow])
    // The claim is open beside what the daemon observed.
    expect(screen.getByText(i18n.t('conflictResolution.claimTitle')).closest('details')).toHaveAttribute('open')
    expect(screen.getByText(i18n.t('conflictResolution.held'))).toBeInTheDocument()
    const button = screen.getByRole('button', { name: i18n.t('conflictResolution.accept') })
    expect(button).toHaveAccessibleDescription(i18n.t('conflictResolution.acceptHint'))
    fireEvent.click(button)
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    const [url, init] = fetch.mock.calls[0] as unknown as [string, RequestInit]
    expect(new URL(url).pathname).toBe('/v1/sprints/3/integration/11/resolutions/0/accept')
    expect(init.method).toBe('POST')
    expect(await screen.findByRole('status')).toHaveTextContent(
      i18n.t('conflictResolution.acceptedIntegrated', { id: 12, status: i18n.t('integrationReview.status.tests_passed') }),
    )
  })

  it('lets a Manager edit the proposal and name the lines the edit drops', async () => {
    // The last edit lost a line: the daemon's report offers it to be named.
    const lastEdit = {
      status: 'not_committed' as const, by: 'Ana', by_user_id: 2, at: '', sod: 'separated',
      edit: { by: 'Ana', files: [{ path: 'page.py', regions: ['side = 1\n'] }], drops: [], sha256: 'a'.repeat(64) },
      observed: { commit: null, problems: [], file_checks: [{ path: 'page.py', ok: false, problems: ['drops'], lost: { ours: ['side = True'] } }] },
    }
    const fetch = vi.fn(async () => respond(201, { accepted: { ...lastEdit, status: 'committed' }, integration: { id: 12, status: 'tests_passed' } }))
    vi.stubGlobal('fetch', fetch)
    renderHeld([{ ...heldRow, resolutions: [{ ...heldAttempt, accepted: lastEdit }] }])
    expect(screen.getByText(i18n.t('conflictResolution.edit.claimTitle', { name: 'Ana', hash: 'a'.repeat(12) }))).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('conflictResolution.edit.open') }))
    const region = screen.getByRole('textbox', { name: i18n.t('conflictResolution.region', { path: 'page.py', number: 1 }) })
    // It starts from the person's last edit, not committed.
    expect(region).toHaveValue('side = 1\n')
    fireEvent.change(region, { target: { value: 'side = 2\n' } })
    const lost = screen.getByRole('checkbox', { name: /side = True/ })
    fireEvent.click(lost)
    const submit = screen.getByRole('button', { name: i18n.t('conflictResolution.edit.submit') })
    // A named drop needs a reason before it is sent.
    expect(submit).toBeDisabled()
    fireEvent.change(screen.getByRole('textbox', { name: i18n.t('conflictResolution.edit.reason') }), { target: { value: 'replaced by side = 2' } })
    fireEvent.click(submit)
    await waitFor(() => expect(fetch).toHaveBeenCalled())
    const [, init] = fetch.mock.calls[0] as unknown as [string, RequestInit]
    expect(JSON.parse(init.body as string)).toEqual({
      edit: {
        files: [{ path: 'page.py', regions: ['side = 2\n'] }],
        drops: [{ path: 'page.py', side: 'ours', line: 'side = True', reason: 'replaced by side = 2' }],
      },
    })
  })

  it('shows the refusal of segregation of duties', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => respond(403, { detail: 'Segregation of duties: you started the sprint, so another person approves it.' })))
    renderHeld([heldRow])
    fireEvent.click(screen.getByRole('button', { name: i18n.t('conflictResolution.accept') }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Segregation of duties')
  })

  it('is not offered to a Viewer, on an older integration or once accepted', () => {
    const { unmount } = renderHeld([heldRow], false)
    expect(screen.queryByRole('button', { name: i18n.t('conflictResolution.accept') })).not.toBeInTheDocument()
    unmount()
    const later: IntegrationHistoryEntry = { id: 12, status: 'tests_passed', trigger: 'manual', commit: 'e'.repeat(40), created_at: '' }
    const again = renderHeld([later, heldRow])
    expect(screen.queryByRole('button', { name: i18n.t('conflictResolution.accept') })).not.toBeInTheDocument()
    again.unmount()
    const done: IntegrationHistoryEntry = {
      ...heldRow,
      resolutions: [{
        ...heldAttempt,
        accepted: {
          status: 'committed', by: 'Ana', by_user_id: 2, at: '', sod: 'separated',
          observed: { commit: 'd'.repeat(40), problems: [], file_checks: [] },
        },
      }],
    }
    renderHeld([done])
    expect(screen.queryByRole('button', { name: i18n.t('conflictResolution.accept') })).not.toBeInTheDocument()
    expect(screen.getByText(i18n.t('conflictResolution.acceptance.committed'))).toBeInTheDocument()
    expect(screen.getByText(i18n.t('conflictResolution.acceptedBy', { name: 'Ana', sod: i18n.t('conflictResolution.sod.separated') }))).toBeInTheDocument()
    expect(screen.getByText('ddddddd')).toBeInTheDocument()
  })
})

describe('the company merge-conflict metrics', () => {
  beforeEach(() => queryClient.clear())
  afterEach(() => {
    queryClient.clear()
    vi.restoreAllMocks()
  })

  it('is labelled observed and gives the reverted share from the ancestry', async () => {
    const get = vi.spyOn(conflictMetricsApi, 'get').mockResolvedValue(metrics)
    render(
      <QueryClientProvider client={queryClient}>
        <ConflictMetrics companyId={4} />
      </QueryClientProvider>,
    )
    const panel = await screen.findByRole('region', { name: i18n.t('conflictMetrics.title') })
    expect(get).toHaveBeenCalledWith(4)
    expect(within(panel).getByText(i18n.t('conflictMetrics.observed'))).toBeInTheDocument()
    expect(within(panel).getByText('1.25')).toBeInTheDocument()
    expect(within(panel).getByText('60%')).toBeInTheDocument()
    expect(within(panel).getByText('50%')).toBeInTheDocument()
    expect(within(panel).getByText('25%')).toBeInTheDocument()
    expect(within(panel).getByText(i18n.t('conflictMetrics.revertedHint', { reverted: 1, inHistory: 3, unobserved: 1 }))).toBeInTheDocument()
  })

  it('says not measured before any resolution was observed again', async () => {
    vi.spyOn(conflictMetricsApi, 'get').mockResolvedValue({
      ...metrics, reverted: { reverted: 0, in_history: 0, unobserved: 2, share: null },
    })
    render(
      <QueryClientProvider client={queryClient}>
        <ConflictMetrics companyId={4} />
      </QueryClientProvider>,
    )
    const panel = await screen.findByRole('region', { name: i18n.t('conflictMetrics.title') })
    expect(within(panel).getByText(i18n.t('conflictMetrics.unmeasured'))).toBeInTheDocument()
  })
})
