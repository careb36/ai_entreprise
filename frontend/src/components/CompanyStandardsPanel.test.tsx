import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CompanyStandardsPanel } from './CompanyStandardsPanel'
import { queryClient } from '../lib/queryClient'
import { api, ApiError, type CompanyStandardsState, type StandardsVersion } from '../services/api'

function version(over: Partial<StandardsVersion>): StandardsVersion {
  return {
    version: 1, status: 'active', sha256: 'a'.repeat(64), source_path: '.fabrique/standards.toml',
    source_commit: 'b'.repeat(40), source_base: 'main', proposed_by: 'ana@example.test', imported_by: 'ana@example.test',
    imported_at: null, activated_by: 'olga@example.test', activated_at: null, single_owner: false, flagged: false,
    ended_by: null, ended_at: null, sandbox_seen: null, refusals: [], fails_on_source: [], result: null,
    origin: 'import', origin_evidence: null, origin_claim: null, reverts_version: null, flagged_at: null,
    measurement: null, ...over,
  }
}

const IN_FORCE = version({
  version: 2,
  result: 'flagged',
  measurement: {
    deliveries: 22, unverifiable: 8, unverifiable_share: 0.364, unverifiable_tolerance: 0.2, min_deliveries: 20,
    standard_findings_per_delivery: 0.5, refutations: {}, pinned: null, loosens_only: false,
    reasons: ['unverifiable share 0.364 over the tolerance 0.2'],
  },
  standards: [{ id: 'ACME-SEC-1', title: 'No env file', rule: 'Never deliver a .env file.', binds: ['*'], kind: 'forbid_path', severity: 'blocking', owner: 'SecOps' }],
})
const STATE: CompanyStandardsState = {
  company_id: 4,
  catalogue: {},
  in_force: IN_FORCE,
  measuring: { unverifiable_tolerance: 0.2, company_tolerance: null, default_tolerance: 0.2, tolerance_range: [0.05, 0.5], min_deliveries: 20, blocked_tolerance: 0.1, sprints: 2 },
  every_delivery: { commands: [{ command: 'make check' }], deprecation: 'deprecated', migrated: false },
}
const REVERT = version({ version: 3, status: 'draft', origin: 'revert', reverts_version: 2, imported_by: null, proposed_by: 'platform:standards' })
const MIGRATION = version({ version: 5, status: 'draft', origin: 'every_delivery', imported_by: null, sha256: 'c'.repeat(64) })
const MIGRATION_FULL = {
  ...MIGRATION,
  standards: [{
    id: 'ED-CMD-1', title: 'Every-delivery command 1', rule: 'Runs on every delivery and exits 0: python3 scripts/check.py',
    binds: ['*'], kind: 'command' as const, severity: 'blocking' as const, owner: 'Owner',
    command: 'python3 scripts/check.py', guards: [{ path: 'scripts/check.py', exclude: [] }],
  }],
}
const full = (v: number): StandardsVersion => ({ 3: { ...REVERT, standards: [] }, 4: { ...PROPOSAL, standards: [] }, 5: MIGRATION_FULL } as Record<number, StandardsVersion>)[v]
const PROPOSAL = version({
  version: 4, status: 'draft', origin: 'agent', imported_by: null, proposed_by: 'agent:ScrumMaster',
  origin_claim: 'Two tasks shipped code without a changelog line.',
  refusals: [{ code: 'guard_missing', message: 'guard scripts/x.py has no file' }],
})

function wrap(role: string) {
  return render(
    <QueryClientProvider client={queryClient}>
      <CompanyStandardsPanel companyId={4} role={role} />
    </QueryClientProvider>,
  )
}

describe('the company standards on the Procedures page', () => {
  beforeEach(() => {
    queryClient.clear()
    vi.spyOn(api, 'getCompanyStandards').mockResolvedValue(STATE)
    vi.spyOn(api, 'listStandardsVersions').mockResolvedValue({ versions: [PROPOSAL, REVERT, IN_FORCE, version({ status: 'superseded' })] })
    vi.spyOn(api, 'getStandardsVersion').mockImplementation(async (_company, v) => full(v))
  })
  afterEach(() => {
    queryClient.clear()
    vi.restoreAllMocks()
  })

  it('shows the flag and the measurement, and lets an Owner put the prepared revert in force', async () => {
    const activate = vi.spyOn(api, 'activateStandards').mockResolvedValue(REVERT)
    wrap('Owner')

    expect(await screen.findByText(/Flagged by the numbers/)).toBeInTheDocument()
    expect(screen.getByText(/22 deliveries, 36% unverifiable/)).toBeInTheDocument()
    expect(screen.getByText('ACME-SEC-1')).toBeInTheDocument()
    expect(await screen.findByText(/Restores the version before v2/)).toBeInTheDocument()

    const revertRow = screen.getByText(/Restores the version before v2/).closest('li') as HTMLElement
    fireEvent.click(within(revertRow).getByRole('button', { name: 'Put in force' }))
    await waitFor(() => expect(activate).toHaveBeenCalledWith(4, 3, undefined))
  })

  it('shows the numbers that never flag a version: rework, claimed not verified, refutations per standard', async () => {
    vi.spyOn(api, 'getCompanyStandards').mockResolvedValue({
      ...STATE,
      in_force: {
        ...IN_FORCE,
        result: null,
        measurement: {
          ...IN_FORCE.measurement!,
          refutations: { 'ACME-SIZE-1': 3, 'ACME-SEC-1': 1 },
          pinned: { sprints: 2, tasks: 10, blocked_rate: 0.1, rework_per_task: 1.5, claim_gap_rate: 0.2 },
        },
      },
    })
    wrap('Viewer')

    expect(await screen.findByText(/never a reason to flag/)).toBeInTheDocument()
    expect(screen.getByText(/1.5 rework requests per pinned task/)).toBeInTheDocument()
    expect(screen.getByText(/20% of the pinned tasks claimed delivered and not verified/)).toBeInTheDocument()
    expect(screen.getByText(/ACME-SEC-1 1, ACME-SIZE-1 3/)).toBeInTheDocument()
  })

  it('says when no standard refuted a delivery', async () => {
    wrap('Viewer')
    expect(await screen.findByText(/no standard refuted a delivery/)).toBeInTheDocument()
  })

  it("labels the agent's reason as a claim and blocks a draft with refusals", async () => {
    wrap('Owner')

    const claim = await screen.findByText(/a claim, not checked/)
    expect(claim).toHaveTextContent('Two tasks shipped code without a changelog line.')
    const row = claim.closest('li') as HTMLElement
    expect(within(row).getByText(/guard scripts\/x.py has no file/)).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Put in force' })).toBeDisabled()
  })

  it('lets a Manager import and migrate but never decide', async () => {
    const migrate = vi.spyOn(api, 'migrateEveryDelivery').mockResolvedValue(version({ status: 'draft', origin: 'every_delivery' }))
    wrap('Manager')

    expect(await screen.findByText(/every-delivery command is deprecated/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Write them as a draft' }))
    await waitFor(() => expect(migrate).toHaveBeenCalledWith(4))
    expect(screen.getByRole('button', { name: 'Import from the repository' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Put in force' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Deactivate/ })).toBeNull()
  })

  it('lets an Owner set the tolerance in percent', async () => {
    const set = vi.spyOn(api, 'setStandardsTolerance').mockResolvedValue({ company_id: 4, measuring: STATE.measuring })
    wrap('Owner')

    const field = await screen.findByRole('spinbutton', { name: /Unverifiable deliveries that flag a version/ })
    fireEvent.change(field, { target: { value: '30' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(set).toHaveBeenCalledWith(4, 0.3))
  })

  it('shows the full draft, its commands and guards, before an Owner can put it in force', async () => {
    vi.spyOn(api, 'listStandardsVersions').mockResolvedValue({ versions: [MIGRATION] })
    let release: (v: StandardsVersion) => void = () => {}
    vi.spyOn(api, 'getStandardsVersion').mockReturnValue(new Promise(resolve => { release = resolve }))
    wrap('Owner')

    expect(await screen.findByText('Loading the full draft to review…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Put in force' })).toBeDisabled()
    release(MIGRATION_FULL)
    expect(await screen.findByText('Guards (hashed by the platform): scripts/check.py')).toBeInTheDocument()
    expect(screen.getByText('python3 scripts/check.py')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Put in force' })).toBeEnabled()
  })

  it('keeps Put in force disabled when the full draft cannot be read', async () => {
    vi.spyOn(api, 'listStandardsVersions').mockResolvedValue({ versions: [MIGRATION] })
    vi.spyOn(api, 'getStandardsVersion').mockRejectedValue(new ApiError(404, 'No such standards version'))
    wrap('Owner')

    expect(await screen.findByText(/Could not load the full draft/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Put in force' })).toBeDisabled()
  })

  it('shows the saved tolerance again after it goes back to the default', async () => {
    const overridden = { ...STATE, measuring: { ...STATE.measuring, unverifiable_tolerance: 0.4, company_tolerance: 0.4 } }
    const get = vi.spyOn(api, 'getCompanyStandards').mockResolvedValue(overridden)
    vi.spyOn(api, 'setStandardsTolerance').mockImplementation(async () => {
      get.mockResolvedValue(STATE)
      return { company_id: 4, measuring: STATE.measuring }
    })
    wrap('Owner')

    const field = await screen.findByRole('spinbutton', { name: /Unverifiable deliveries that flag a version/ })
    expect(field).toHaveValue(40)
    fireEvent.click(screen.getByRole('button', { name: /Back to the default/ }))
    await waitFor(() => expect(screen.getByRole('spinbutton', { name: /Unverifiable deliveries that flag a version/ })).toHaveValue(20))
  })
})
