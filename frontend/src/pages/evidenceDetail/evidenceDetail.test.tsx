import { fireEvent, render, screen, within } from '@testing-library/react'
import i18n from 'i18next'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ClaimList } from './ClaimList'
import { CheckList, VerdictSummary } from './Checks'
import { VerificationHistory } from './VerificationHistory'
import { HumanReview, useReviewDraft } from './HumanReview'
import { useApproveAgentRun } from '../../hooks/useQueries'
import { useAuthStore } from '../../store/useAuthStore'
import type { AgentRun, AgentRunVerification } from '../../services/api'
import es from '../../i18n/es.json'

vi.mock('../../hooks/useQueries', () => ({ useApproveAgentRun: vi.fn() }))
const approve = vi.fn()

function verification(id: number, checks: AgentRunVerification['checks'], verdict: AgentRunVerification['verdict'] = 'unverifiable'): AgentRunVerification {
  return { id, verdict, checks, evidence: null, observed_at: `2026-12-01T03:2${id}:00Z`, audit_log_id: null }
}

function Review({ run }: { run: AgentRun }) {
  return <HumanReview companyId={42} run={run} draft={useReviewDraft()} />
}

describe('the evidence page, made readable (issue #793, phase 6)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    void i18n.changeLanguage('en')
    vi.mocked(useApproveAgentRun).mockReturnValue({ mutate: approve, isPending: false, isError: false, isSuccess: false } as never)
  })
  afterEach(() => useAuthStore.setState({ user: null }))

  it('renders a claim as words, paths and rows, never as raw JSON', () => {
    const { container } = render(<ClaimList claims={{
      files: ['src/app.py', 'tests/test_app.py'],
      summary: 'Adds a greeting',
      metrics: [{ name: 'accuracy', value: 0.91, split: 'test' }],
      reviewed: false,
    }} />)
    expect(screen.getByText('Files')).toHaveAttribute('title', 'files')
    const paths = screen.getByRole('list', { name: '2 paths claimed' })
    expect(within(paths).getAllByRole('listitem').map(item => item.textContent)).toEqual(['src/app.py', 'tests/test_app.py'])
    expect(screen.getByText('Adds a greeting')).toBeInTheDocument()
    expect(screen.getByText('Metrics')).toBeInTheDocument()
    expect(screen.getByText('accuracy')).toBeInTheDocument()
    expect(screen.getByText('Data split')).toBeInTheDocument()
    expect(screen.getByText('No')).toBeInTheDocument()
    // A key no map names still reads in words.
    expect(screen.getByText('Reviewed')).toBeInTheDocument()
    expect(container.textContent).not.toContain('[')
    expect(container.textContent).not.toContain('"')
  })

  it('shows a claimed number with every digit the producer stated', () => {
    render(<ClaimList claims={{ metrics: [{ name: 'loss', value: 0.000123 }, { name: 'recall', value: 0.99999 }], samples: 1234567 }} />)
    expect(screen.getByText('0.000123')).toBeInTheDocument()
    expect(screen.getByText('0.99999')).toBeInTheDocument()
    expect(screen.getByText('1234567')).toBeInTheDocument()
    expect(screen.queryByText('0')).not.toBeInTheDocument()
    expect(screen.queryByText('1')).not.toBeInTheDocument()
  })

  it('names the claim fields in Spanish', async () => {
    i18n.addResourceBundle('es', 'translation', es)
    await i18n.changeLanguage('es')
    render(<ClaimList claims={{ files: ['app.py'], summary: 'Saludo' }} />)
    expect(screen.getByText('Archivos')).toBeInTheDocument()
    expect(screen.getByText('Resumen')).toBeInTheDocument()
  })

  it('opens what was refuted or not checked, then passes with something to read, and folds the plain passes with their count', () => {
    render(<CheckList checks={[
      { name: 'artifact_nonempty', outcome: 'pass', observation: '42 bytes' },
      { name: 'dependencies_installed', outcome: 'unverifiable', observation: 'install not run' },
      { name: 'sandbox', outcome: 'pass', observation: 'ran on the host', finding: true },
      { name: 'grounded', outcome: 'refuted', observation: 'no such package' },
    ]} />)
    const rows = screen.getAllByRole('listitem')
    expect(rows).toHaveLength(3)
    expect(rows[0]).toHaveTextContent('Packages exist in their registry')
    expect(rows[0]).toHaveTextContent('Refuted')
    expect(rows[1]).toHaveTextContent('install not run')
    expect(screen.getByRole('heading', { name: 'Passed, with something to read' })).toBeInTheDocument()
    expect(rows[2]).toHaveTextContent('ran on the host')
    expect(screen.queryByText('Delivery is not empty')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '1 check passed' }))
    expect(screen.getByText('Delivery is not empty')).toBeInTheDocument()
    expect(screen.getByText('artifact_nonempty').tagName).toBe('CODE')
  })

  it('says why beside the verdict: what refuted it, what could not be checked, what to read', () => {
    render(<VerdictSummary verdict="refuted" checks={[
      { name: 'grounded', outcome: 'refuted', observation: '' },
      { name: 'dependencies_installed', outcome: 'unverifiable', observation: '' },
      { name: 'sandbox', outcome: 'pass', observation: '', finding: true },
    ]} />)
    const summary = screen.getByRole('region', { name: 'Verdict' })
    expect(summary).toHaveTextContent('Refuted: Packages exist in their registry')
    expect(summary).toHaveTextContent('Could not be checked: Dependencies install')
    expect(summary).toHaveTextContent('Passed, with something to read: Where the code ran')
  })

  it('words what the verdict did not check from the server codes, once, in both languages', async () => {
    i18n.addResourceBundle('es', 'translation', es)
    const checks = [
      { name: 'files_written', outcome: 'pass' as const, observation: '2 file(s) written' },
      { name: 'claimed_tests_evidenced', outcome: 'pass' as const, observation: 'no claims', nothing_to_check: true },
      { name: 'sandbox', outcome: 'pass' as const, observation: 'on the host', finding: true },
    ]
    const gaps = [
      { code: 'ran_unisolated', checks: ['sandbox'] },
      { code: 'criteria_unmeasured', checks: ['criteria_tests'], items: ['REQ-1.2'] },
      { code: 'nothing_to_check_for', checks: ['claimed_tests_evidenced'] },
      { code: 'from_a_newer_server', checks: [] },
    ]
    const { rerender } = render(<VerdictSummary verdict="verified" checks={checks} gaps={gaps} restsOn={['files_written']} />)
    const list = screen.getByRole('list', { name: 'What this verdict did not check' })
    expect(within(list).getAllByRole('listitem').map(item => item.textContent)).toEqual([
      'The code ran outside a sandbox.',
      'Acceptance criteria with no test result: REQ-1.2.',
      'There was nothing to check for: Claimed tests have evidence.',
      'Something this page has no words for yet (from_a_newer_server).',
    ])
    const summary = screen.getByRole('region', { name: 'Verdict' })
    expect(summary).toHaveTextContent('Rests on what the platform observed: Files written as claimed')
    expect(summary).toHaveTextContent('2 passed · 1 with nothing to check')
    // The list already says it.
    expect(summary).not.toHaveTextContent('something to read')
    await i18n.changeLanguage('es')
    rerender(<VerdictSummary verdict="verified" checks={[...checks]} gaps={gaps} restsOn={['files_written']} />)
    expect(screen.getByRole('list', { name: es.evidence.notChecked })).toHaveTextContent(es.evidence.gap.ran_unisolated)
  })

  it('folds the checks that had nothing to check apart from the passed ones, and an older record with the passes', () => {
    render(<CheckList checks={[
      { name: 'artifact_nonempty', outcome: 'pass', observation: '42 bytes', nothing_to_check: false },
      { name: 'files_written', outcome: 'pass', observation: 'an older record' },
      { name: 'claimed_files_present', outcome: 'pass', observation: 'no file paths claimed', nothing_to_check: true },
    ]} />)
    expect(screen.getByRole('button', { name: '2 checks passed' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '1 check had nothing to check' }))
    expect(screen.getByRole('listitem')).toHaveTextContent('Nothing to check')
    expect(screen.queryByTestId('check-outcome-pass')).not.toBeInTheDocument()
  })

  it('puts the verdict first with the checks it rests on, counted', () => {
    render(<VerdictSummary verdict="refuted" observedAt="2026-12-01T03:29:00Z" checks={[
      { name: 'a', outcome: 'pass', observation: '' },
      { name: 'b', outcome: 'refuted', observation: '' },
      { name: 'c', outcome: 'pass', observation: '' },
    ]} />)
    const summary = screen.getByRole('region', { name: 'Verdict' })
    expect(within(summary).getByTestId('verdict-refuted')).toHaveTextContent('Refuted')
    expect(summary).toHaveTextContent('1 refuted · 2 passed')
    expect(summary).toHaveTextContent('Observed by the Verifier on')
  })

  it('reads each verification against the one before, listing only what changed', () => {
    const onVerify = vi.fn()
    render(<VerificationHistory isError={false} verifying={false} verifyFailed={false} onVerify={onVerify} verifications={[
      verification(1, [
        { name: 'artifact_nonempty', outcome: 'pass', observation: '42 bytes' },
        { name: 'tests_run', outcome: 'unverifiable', observation: 'not run' },
      ]),
      verification(2, [
        { name: 'artifact_nonempty', outcome: 'pass', observation: '42 bytes' },
        { name: 'tests_run', outcome: 'pass', observation: '3 passed' },
      ], 'verified'),
      verification(3, [
        { name: 'artifact_nonempty', outcome: 'pass', observation: '42 bytes' },
        { name: 'tests_run', outcome: 'pass', observation: '3 passed' },
      ], 'verified'),
    ]} />)
    const rows = within(screen.getByRole('list', { name: 'Verification history' })).getAllByRole('listitem')
      .filter(item => item.parentElement?.tagName === 'OL')
    expect(rows[0]).toHaveTextContent('2 checks: 1 unverifiable · 1 passed')
    expect(rows[1]).toHaveTextContent('1 change since #1')
    expect(rows[1]).toHaveTextContent('Tests run')
    expect(rows[1]).toHaveTextContent('Unverifiable')
    expect(rows[1]).toHaveTextContent('Pass')
    // The unchanged check is not repeated.
    expect(rows[1]).not.toHaveTextContent('Delivery is not empty')
    expect(rows[2]).toHaveTextContent('Same outcomes as #2.')
    fireEvent.click(screen.getByRole('button', { name: 'Verify' }))
    expect(onVerify).toHaveBeenCalledOnce()
  })

  it("starts the approver as the signed-in person's name, editable, and still with no decision", () => {
    useAuthStore.setState({ user: { user_id: 1, email: 'ada@example.com', full_name: 'Ada Lovelace' } })
    const run = { id: 7, reviewed_by: null } as unknown as AgentRun
    render(<Review run={run} />)
    expect(screen.getByLabelText('Approver name')).toHaveValue('Ada Lovelace')
    expect(screen.getByText('Filled in from your session. The name is recorded as typed.')).toBeInTheDocument()
    expect(screen.getByLabelText('Decision')).toHaveValue('')
    fireEvent.change(screen.getByLabelText('Decision'), { target: { value: 'approved' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save decision' }))
    expect(approve).toHaveBeenCalledWith({ company_id: 42, approver_name: 'Ada Lovelace', decision: 'approved' })
  })

  it('names an MCP call sent with no answer as outcome unknown, not retried (issue #934)', () => {
    render(<CheckList checks={[{
      name: 'tools_used', outcome: 'pass', observation: '2 MCP tool call(s)',
      calls: [
        { server: 'tracker', tool: 'create', is_error: true, outcome: 'unknown' },
        { server: 'tracker', tool: 'search', is_error: false, outcome: 'completed' },
      ],
    }]} />)
    const unknown = screen.getByTestId('tool-outcome-unknown')
    expect(within(unknown).getAllByRole('listitem').map(item => item.textContent)).toEqual(['tracker.create: outcome unknown — not retried'])
    expect(es.evidence.outcomeUnknown).toBe('{{tool}}: resultado desconocido — no se reintentó')
  })

  it("words an observation that has a code, keeps a tool's output as written and shows an older record as stored", async () => {
    await i18n.changeLanguage('es')
    const failed = {
      name: 'tests_run', outcome: 'refuted' as const, observation: '`pytest -q` exited 1: assert 1 == 2',
      message_key: 'serverText.observed.tests_failed', message_quote: 'assert 1 == 2',
      message_params: { command: '`pytest -q`', exit: 1, cut: '' },
    }
    const older = { name: 'grounded', outcome: 'refuted' as const, observation: 'no registry has pypi:nope' }
    render(<CheckList checks={[failed, older]} />)
    expect(screen.getByText('Pruebas: `pytest -q` terminó con código 1.')).toBeInTheDocument()
    expect(screen.getByText('assert 1 == 2')).toHaveAttribute('data-quote')
    expect(screen.getByText('no registry has pypi:nope')).toBeInTheDocument()
    render(<VerificationHistory verifications={[verification(1, []), verification(2, [failed])]} isError={false} verifying={false} verifyFailed={false} />)
    expect(screen.getAllByText('Pruebas: `pytest -q` terminó con código 1.')).toHaveLength(2)
  })

  it('says who supplied the evidence of each verification, and that an earlier one is unknown', () => {
    const history = [
      verification(1, []),
      { ...verification(2, []), evidence_origin: { kind: 'platform' as const } },
      { ...verification(3, []), evidence_origin: { kind: 'user' as const, id: 3, supplied: true } },
      { ...verification(4, []), evidence_origin: { kind: 'api_token' as const, id: 9, supplied: false } },
    ]
    render(<VerificationHistory verifications={history} isError={false} verifying={false} verifyFailed={false} />)
    const rows = within(screen.getByRole('list', { name: 'Verification history' })).getAllByRole('listitem')
    expect(rows[0]).toHaveTextContent('Origin of the evidence not recorded')
    expect(rows[1]).toHaveTextContent('Observed by the platform')
    expect(rows[2]).toHaveTextContent('Evidence supplied by user #3')
    expect(rows[3]).toHaveTextContent('Requested by API token #9, with no evidence')
    // Without onVerify (the factory's own run) nobody is offered to verify it.
    expect(screen.queryByRole('button', { name: 'Verify' })).not.toBeInTheDocument()
  })

  it('marks a check on supplied evidence and words why nothing was observed, in both languages', async () => {
    const checks = [
      { name: 'tests_run', outcome: 'pass' as const, observation: '`pytest` passed', basis: 'supplied' as const },
      { name: 'observed_by_platform', outcome: 'unverifiable' as const, observation: 'raw text', cause: 'supplied_evidence' },
    ]
    const { rerender } = render(<CheckList checks={checks} />)
    expect(screen.getByText('On supplied evidence')).toBeInTheDocument()
    expect(screen.getByText(/it can refute this run, not verify it/)).toBeInTheDocument()
    await i18n.changeLanguage('es')
    rerender(<CheckList checks={[...checks]} />)
    expect(screen.getByText(es.evidence.suppliedCheck)).toBeInTheDocument()
    expect(screen.getByText(es.evidence.notObserved.supplied_evidence)).toBeInTheDocument()
    expect(screen.queryByText('raw text')).not.toBeInTheDocument()
  })
})
