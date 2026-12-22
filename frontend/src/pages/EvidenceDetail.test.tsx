import { fireEvent, render, screen, within } from '@testing-library/react'
import i18n from 'i18next'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import EvidenceDetail from './EvidenceDetail'
import {
  useAgentRun,
  useAgentRunApprovals,
  useAgentRunVerifications,
  useApproveAgentRun,
  useAuditVerification,
  useVerifyAgentRun,
} from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { ApiError } from '../services/api'
import { useRunChanges } from '../services/reviewChanges'
import { useRunCost } from '../services/cost'
import es from '../i18n/es.json'

vi.mock('../services/reviewChanges', () => ({
  useRunChanges: vi.fn(() => ({ data: undefined, isLoading: false, isError: false })),
}))

vi.mock('../services/runLogs', () => ({
  useRunLogs: vi.fn(() => ({ data: { logs: [] }, isLoading: false, isError: false })),
  useRunLog: vi.fn(() => ({ data: undefined, isLoading: false, isError: false })),
  refusalOf: vi.fn(),
}))

vi.mock('../services/cost', async importOriginal => ({
  ...(await importOriginal<typeof import('../services/cost')>()),
  useRunCost: vi.fn(() => ({ data: undefined })),
}))

vi.mock('../services/runReviews', () => {
  const idle = () => ({ mutate: vi.fn(), isPending: false, isError: false, isSuccess: false })
  return {
    useReviewComments: vi.fn(() => ({ data: { comments: [] } })),
    useRunReviews: vi.fn(() => ({ data: { reviews: [] } })),
    useAddReviewComment: vi.fn(idle),
    useResolveReviewComment: vi.fn(idle),
    useSubmitReview: vi.fn(idle),
    useRunPublications: vi.fn(() => ({ data: { publications: [] } })),
    usePublishRun: vi.fn(idle),
    useSyncComments: vi.fn(idle),
  }
})

vi.mock('../hooks/useQueries', () => ({
  useAgentRun: vi.fn(),
  useAgentRunApprovals: vi.fn(),
  useAgentRunVerifications: vi.fn(),
  useApproveAgentRun: vi.fn(),
  useAuditVerification: vi.fn(),
  useCurrentRole: vi.fn(() => 'Manager'),
  useVerifyAgentRun: vi.fn(),
}))

const mockedUseAgentRun = vi.mocked(useAgentRun)
const mockedUseAgentRunApprovals = vi.mocked(useAgentRunApprovals)
const mockedUseAgentRunVerifications = vi.mocked(useAgentRunVerifications)
const mockedUseApproveAgentRun = vi.mocked(useApproveAgentRun)
const mockedUseAuditVerification = vi.mocked(useAuditVerification)
const mockedUseVerifyAgentRun = vi.mocked(useVerifyAgentRun)
const approveMutation = vi.fn()

function setup(id = '7') {
  return render(
    <MemoryRouter initialEntries={[`/evidence/${id}`]}>
      <Routes><Route path="/evidence/:runId" element={<EvidenceDetail />} /></Routes>
    </MemoryRouter>,
  )
}

const RUN = {
  id: 7,
  company_id: 42,
  external_ref: 'issue-27-run',
  version: 1,
  producer: 'github',
  model: null,
  agent_role: 'Developer',
  subject: null,
  claims: { title: 'Adds backend/app/crypto.py with Fernet encryption', summary: 'Crypto implementation added' },
  artifact_text: '',
  artifact_digest: 'digest',
  artifact_size: 0,
  status: 'refuted',
  started_at: null,
  finished_at: null,
  ingested_at: '2026-10-15T12:00:00Z',
  audit_log_id: 10,
  latest_approval: null,
}

describe('Evidence detail', () => {
  it.each(['bad', '7x', '0', '-1', '1.5', '9007199254740992'])('rejects malformed run ID %s without querying', id => {
    setup(id)
    expect(screen.getByRole('alert')).toHaveTextContent(`Invalid run ID: ${id}`)
    expect(mockedUseAgentRun).not.toHaveBeenCalled()
  })

  it('names a run that was not found', () => {
    mockedUseAgentRun.mockReturnValue({ isError: true, error: new ApiError(404, 'missing') } as never)
    setup()
    expect(screen.getByRole('alert')).toHaveTextContent('Run #7 was not found')
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to evidence' })).toHaveAttribute('href', '/evidence')
  })

  it('names a run that failed to load and offers Retry', () => {
    const refetch = vi.fn()
    mockedUseAgentRun.mockReturnValue({ isError: true, error: new ApiError(503, 'failed'), refetch } as never)
    setup()
    expect(screen.getByRole('alert')).toHaveTextContent('Failed to load run #7')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(refetch).toHaveBeenCalledOnce()
  })

  beforeEach(() => {
    vi.clearAllMocks()
    void i18n.changeLanguage('en')
    useAppStore.setState({ companyId: 42, companyName: 'Example', activeSprintId: null })
    mockedUseAgentRun.mockReturnValue({ data: RUN, isLoading: false, isError: false } as never)
    mockedUseAgentRunVerifications.mockReturnValue({
      data: {
        verifications: [{
          id: 2,
          verdict: 'refuted',
          checks: [{
            name: 'artifact_nonempty',
            outcome: 'refuted',
            observation: 'claims present but artifact is empty (0 bytes)',
          }],
          evidence: null,
          observed_at: '2026-10-15T12:30:00Z',
          audit_log_id: 11,
        }],
      },
      isLoading: false,
      isError: false,
    } as never)
    mockedUseAgentRunApprovals.mockReturnValue({
      data: { approvals: [] },
      isLoading: false,
      isError: false,
    } as never)
    mockedUseAuditVerification.mockReturnValue({
      data: {
        interaction_id: 'agent-run:issue-27-run',
        summary: { valid: 0, invalid: 0, unsigned: 1, legacy: 1 },
        rows: [
          { id: 10, action: 'agent_run_ingested', status: 'unsigned', mode: 'unsigned' },
          { id: 11, action: 'agent_run_verified', status: 'legacy', mode: 'legacy' },
        ],
      },
      isLoading: false,
      isError: false,
      error: null,
    } as never)
    mockedUseVerifyAgentRun.mockReturnValue({ mutate: vi.fn(), isPending: false, isError: false } as never)
    mockedUseApproveAgentRun.mockReturnValue({
      mutate: approveMutation,
      isPending: false,
      isError: false,
      isSuccess: false,
    } as never)
  })

  it('shows a claim beside the concrete observation', () => {
    setup()
    expect(mockedUseAuditVerification).toHaveBeenCalledWith('issue-27-run', 42)
    // The claim and the observation are separate regions, each named by its own heading.
    const claimedPanel = screen.getByRole('region', { name: i18n.t('evidence.claimed') })
    expect(within(claimedPanel).getByText('Adds backend/app/crypto.py with Fernet encryption')).toBeInTheDocument()
    const observedPanel = screen.getByRole('region', { name: i18n.t('evidence.observed') })
    expect(within(observedPanel).getByText('claims present but artifact is empty (0 bytes)')).toBeInTheDocument()
    expect(within(observedPanel).queryByText('Adds backend/app/crypto.py with Fernet encryption')).not.toBeInTheDocument()
    // A check reads in words, its name beside it as code.
    expect(within(observedPanel).getByText('Delivery is not empty')).toBeInTheDocument()
    expect(within(observedPanel).getByText('artifact_nonempty').tagName).toBe('CODE')
  })

  it("shows the run's tokens and cost, and the estimate apart", () => {
    vi.mocked(useRunCost).mockReturnValue({
      data: {
        run_id: 7, version: 1, turns: 2, reported_turns: 1, estimated_turns: 1, unavailable_turns: 0,
        reported_tokens: 1500, input_tokens: 1000, output_tokens: 500, estimated_tokens: 900,
        cost_cents: 42, reason: null, unpriced_models: [], models: ['coder'], price_source: 'models.dev',
      },
    } as never)
    setup()
    const card = screen.getByRole('region', { name: 'Cost of this run' })
    expect(card).toHaveTextContent('$0.42')
    expect(card).toHaveTextContent('1.0k in · 500 out tokens')
    expect(card).toHaveTextContent('900 estimated tokens, not priced')
    expect(card).toHaveTextContent('Models: coder · prices from models.dev')
  })

  it("shows the Reviewer agent's suggestion as a claim beside the review form", () => {
    mockedUseAgentRun.mockReturnValue({
      data: {
        ...RUN, reviewed_by: 'Reviewer agent', reviewed_at: '2026-10-15T13:00:00Z',
        suggested_decision: 'rejected', suggested_category: 'quality', suggested_reason: 'The artifact is empty while the claims name a file.',
      },
      isLoading: false,
      isError: false,
    } as never)
    setup()

    const aside = screen.getByRole('complementary', { name: "The Reviewer agent's suggestion" })
    expect(aside).toHaveTextContent('Reviewer agent')
    expect(aside).toHaveTextContent('Rejected · Quality')
    expect(aside).toHaveTextContent('The artifact is empty while the claims name a file.')
    expect(aside).toHaveTextContent('never a decision: the review below is yours')
    // The form starts with no decision at all: neither the suggestion nor a default.
    expect(screen.getByRole('combobox', { name: /Decision/ })).toHaveValue('')
  })

  it('records no review until the person chooses a decision', () => {
    setup()
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.approverName')), { target: { value: 'Ada' } })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('evidence.submitReview') }))
    expect(screen.getByRole('alert')).toHaveTextContent(i18n.t('evidence.decisionRequired'))
  })

  it('says when the Reviewer agent could not suggest, and shows nothing before it looked', () => {
    setup()
    expect(screen.queryByRole('complementary', { name: "The Reviewer agent's suggestion" })).not.toBeInTheDocument()

    mockedUseAgentRun.mockReturnValue({
      data: { ...RUN, reviewed_by: 'Reviewer agent', reviewed_at: '2026-10-15T13:00:00Z', suggested_decision: null },
      isLoading: false,
      isError: false,
    } as never)
    setup()
    expect(screen.getByRole('complementary', { name: "The Reviewer agent's suggestion" }))
      .toHaveTextContent('The Reviewer agent could not suggest a decision; it is left to people.')
  })

  it('shows an Evidence › Run breadcrumb instead of a back link', () => {
    setup()
    const breadcrumb = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(within(breadcrumb).getAllByRole('listitem').map(item => item.textContent)).toEqual(['Evidence', 'Run #7'])
    expect(within(breadcrumb).getByRole('link', { name: 'Evidence' })).toHaveAttribute('href', '/evidence')
    expect(within(breadcrumb).queryByRole('link', { name: 'Run #7' })).not.toBeInTheDocument()
    expect(document.querySelector('[aria-current]')).toBeNull()
    expect(screen.queryByRole('link', { name: 'Back to evidence' })).not.toBeInTheDocument()
  })

  it('names the audit actions in the chosen language, the raw action beside, and words an unknown one by rule', async () => {
    mockedUseAuditVerification.mockReturnValue({
      data: {
        interaction_id: 'agent-run:issue-27-run',
        summary: { valid: 0, invalid: 0, unsigned: 2, legacy: 0 },
        rows: [
          { id: 10, action: 'agent_run_ingested', status: 'unsigned', mode: 'unsigned' },
          { id: 12, action: 'agent_run_archived', status: 'unsigned', mode: 'unsigned' },
        ],
      },
      isLoading: false,
      isError: false,
      error: null,
    } as never)
    i18n.addResourceBundle('es', 'translation', es)
    await i18n.changeLanguage('es')
    setup()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('evidence.signatureStatus') }))
    expect(screen.getByText('Ejecución registrada')).toBeInTheDocument()
    expect(screen.queryByText('Agent run ingested')).not.toBeInTheDocument()
    expect(screen.getByText('agent_run_ingested').tagName).toBe('CODE')
    // An action no map names yet still reads in words, never as a raw key.
    expect(screen.getByText('Agent run archived')).toBeInTheDocument()
  })

  it('renders unsigned and legacy audit rows without the valid style', () => {
    setup()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('evidence.signatureStatus') }))
    const unsigned = screen.getByTestId('signature-row-unsigned')
    const legacy = screen.getByTestId('signature-row-legacy')
    expect(unsigned).toHaveTextContent(i18n.t('evidence.signature.unsigned'))
    expect(legacy).toHaveTextContent(i18n.t('evidence.signature.legacy'))
    expect(unsigned.className).not.toContain('emerald')
    expect(legacy.className).not.toContain('emerald')
    expect(screen.getByTestId('signature-unsigned')).toHaveTextContent('1')
    expect(screen.getByTestId('signature-legacy')).toHaveTextContent('1')
  })

  it('does not submit a rejection with blank feedback and shows validation', () => {
    setup()
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.approverName')), { target: { value: 'Reviewer' } })
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.decision')), { target: { value: 'rejected' } })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('evidence.submitReview') }))

    expect(approveMutation).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent(i18n.t('evidence.feedbackRequired'))
  })

  it('flags legacy company ownership separately from signature verification', () => {
    mockedUseAuditVerification.mockReturnValue({
      data: {
        interaction_id: 'agent-run:issue-27-run',
        summary: { valid: 1, invalid: 0, unsigned: 0, legacy: 0 },
        rows: [{ id: 10, action: 'old', status: 'valid', mode: 'hmac-sha256', company_id: null, legacy: true }],
      },
      isLoading: false,
      isError: false,
      error: null,
    } as never)
    setup()
    fireEvent.click(screen.getByRole('button', { name: i18n.t('evidence.signatureStatus') }))
    expect(screen.getByTestId('legacy-company')).toHaveTextContent(i18n.t('evidence.legacyCompany'))
    expect(screen.getByTestId('legacy-company').className).not.toContain('emerald')
    expect(screen.getByTestId('signature-row-valid')).toBeInTheDocument()
  })

  it('links a task-worker run back to the task it delivered', () => {
    // The run set up in beforeEach, from the producer 'github'.
    const base = mockedUseAgentRun(42, 7) as unknown as { data: Record<string, unknown> }
    mockedUseAgentRun.mockReturnValue({
      ...base,
      data: {
        ...base.data,
        external_ref: 'task-2',
        producer: 'le-fabrique-task-worker',
        subject: { sprint_id: 7, backlog_item_id: 2, title: 'Encrypt credentials' },
      },
    } as never)
    setup()
    expect(screen.getByRole('heading', { level: 1, name: 'Encrypt credentials' })).toBeInTheDocument()
    expect(screen.getByText('task-2').tagName).toBe('CODE')
    expect(screen.getByRole('link', { name: 'Open the task' })).toHaveAttribute('href', '/sprints/7/tasks/2')
    // The in-house worker is not named; another producer is (below).
    expect(screen.queryByText('le-fabrique-task-worker')).not.toBeInTheDocument()
  })

  it('offers to verify another producer\'s run, never the factory\'s own', () => {
    const { unmount } = setup()
    expect(screen.getByRole('button', { name: 'Verify' })).toBeInTheDocument()
    unmount()
    mockedUseAgentRun.mockReturnValue({ data: { ...RUN, producer: 'le-fabrique-graph' }, isLoading: false, isError: false } as never)
    setup()
    expect(screen.queryByRole('button', { name: 'Verify' })).not.toBeInTheDocument()
  })

  it("closes the review form and drops the repeated history on the factory's own run, verified once", () => {
    mockedUseAgentRun.mockReturnValue({ data: { ...RUN, producer: 'le-fabrique-task-worker' }, isLoading: false, isError: false } as never)
    setup()
    expect(screen.queryByRole('list', { name: 'Verification history' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText(i18n.t('evidence.decision'))).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /^Human review/ }))
    expect(screen.getByLabelText(i18n.t('evidence.decision'))).toHaveValue('')
  })

  it('opens the audit rows by itself when a signature is invalid', () => {
    mockedUseAuditVerification.mockReturnValue({
      data: { interaction_id: 'x', summary: { valid: 0, invalid: 1, unsigned: 0, legacy: 0 }, rows: [{ id: 10, action: 'old', status: 'invalid', mode: 'hmac-sha256' }] },
      isLoading: false, isError: false, error: null,
    } as never)
    setup()
    expect(screen.getByTestId('signature-row-invalid')).toBeInTheDocument()
  })

  it('does not put evidence a caller supplied under "Observed"', () => {
    const base = mockedUseAgentRunVerifications(42, 7) as unknown as { data: { verifications: Record<string, unknown>[] } }
    mockedUseAgentRunVerifications.mockReturnValue({
      ...base,
      data: { verifications: [{ ...base.data.verifications[0], evidence_origin: { kind: 'api_token', id: 4, supplied: true } }] },
    } as never)
    setup()
    expect(screen.getByRole('heading', { name: 'Checked on supplied evidence' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Observed' })).not.toBeInTheDocument()
    expect(screen.getAllByText('Evidence supplied by API token #4').length).toBeGreaterThan(0)
  })

  it('offers no task link for a run from another producer, even with a task-shaped subject', () => {
    // The run set up in beforeEach, from the producer 'github'.
    const base = mockedUseAgentRun(42, 7) as unknown as { data: Record<string, unknown> }
    mockedUseAgentRun.mockReturnValue({
      ...base,
      data: { ...base.data, subject: { sprint_id: 7, backlog_item_id: 2, title: 'Encrypt credentials' } },
    } as never)
    setup()
    expect(screen.queryByRole('link', { name: 'Open the task' })).not.toBeInTheDocument()
    expect(screen.queryByText('Encrypt credentials')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'issue-27-run' })).toBeInTheDocument()
    expect(screen.getByText('github')).toBeInTheDocument()
    expect(document.querySelector('a[href^="/sprints/"]')).toBeNull()
  })

  it('keeps the review draft across a visit to the Files tab', () => {
    setup()
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.approverName')), { target: { value: 'Grace' } })
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.decision')), { target: { value: 'rejected' } })
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.feedbackRequiredLabel')), { target: { value: 'Missing tests' } })
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.rejectionCategory')), { target: { value: 'quality' } })

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('review.tabs.files') }))
    expect(screen.queryByLabelText(i18n.t('evidence.decision'))).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: i18n.t('review.tabs.overview') }))

    expect(screen.getByLabelText(i18n.t('evidence.approverName'))).toHaveValue('Grace')
    expect(screen.getByLabelText(i18n.t('evidence.decision'))).toHaveValue('rejected')
    expect(screen.getByLabelText(i18n.t('evidence.feedbackRequiredLabel'))).toHaveValue('Missing tests')
    expect(screen.getByLabelText(i18n.t('evidence.rejectionCategory'))).toHaveValue('quality')
  })

  it('opens the files changed as a tab with their count, and back to the overview', () => {
    vi.mocked(useRunChanges).mockReturnValue({
      data: {
        run_id: 7, source: 'workspace', observed_by: { verification_id: 3, observed_at: '' }, reason: null,
        files: [{ path: 'backend/app/crypto.py', old_path: null, change: 'added', additions: 2, deletions: 0, patch: '@@ -0,0 +1,2 @@\n+a\n+b', omitted: null }],
        files_not_shown: 0, totals: { files: 1, additions: 2, deletions: 0 }, declared_not_observed: [],
      },
      isLoading: false,
      isError: false,
    } as never)
    setup()
    const filesTab = screen.getByRole('tab', { name: `${i18n.t('review.tabs.files')}1` })
    expect(screen.getByRole('tab', { name: i18n.t('review.tabs.overview') })).toHaveAttribute('aria-selected', 'true')

    fireEvent.click(filesTab)
    expect(screen.getByRole('article', { name: 'backend/app/crypto.py' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: i18n.t('review.panel.submit') })).toBeInTheDocument()
    expect(screen.queryByText(i18n.t('evidence.claimVsObservation'))).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('tab', { name: i18n.t('review.tabs.overview') }))
    expect(screen.getByText(i18n.t('evidence.claimVsObservation'))).toBeInTheDocument()
  })

  it('submits the exact rejection body when feedback is provided', () => {
    setup()
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.approverName')), { target: { value: ' Reviewer ' } })
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.decision')), { target: { value: 'rejected' } })
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.feedbackRequiredLabel')), { target: { value: '  Missing artifact  ' } })
    fireEvent.change(screen.getByLabelText(i18n.t('evidence.rejectionCategory')), { target: { value: 'security' } })
    fireEvent.click(screen.getByRole('button', { name: i18n.t('evidence.submitReview') }))

    expect(approveMutation).toHaveBeenCalledWith({
      company_id: 42,
      approver_name: 'Reviewer',
      decision: 'rejected',
      feedback: 'Missing artifact',
      rejection_category: 'security',
    })
  })
})
