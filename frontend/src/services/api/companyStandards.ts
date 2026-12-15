import type { Http } from './client'

/** One company standard as the backend parsed it from `.fabrique/standards.toml` (issue #700). */
export interface CompanyStandard {
  id: string
  title: string
  rule: string
  binds: string[]
  kind: 'command' | 'forbid_pattern' | 'require_together' | 'max_lines' | 'forbid_path'
  severity: 'blocking' | 'finding'
  /** A declaration in the file: a claim, not who is accountable. */
  owner: string
  paths?: string[]
  command?: string
  folder?: string
  guards?: { path: string; exclude: string[] }[]
}

export interface StandardsRefusal {
  code: string
  message: string
  standard?: string
  field?: string
}

/** Who wrote a draft: a person's import, the ScrumMaster, the platform's revert, the every-delivery migration. */
export type StandardsOrigin = 'import' | 'agent' | 'revert' | 'every_delivery'

/** What the platform measured of a version (decision 2); observations only. */
export interface StandardsMeasurement {
  deliveries: number
  unverifiable: number
  unverifiable_share: number
  unverifiable_tolerance: number
  min_deliveries: number
  standard_findings_per_delivery: number
  refutations: Record<string, number>
  pinned: { sprints: number; tasks: number; blocked_rate: number; rework_per_task: number; claim_gap_rate?: number } | null
  loosens_only: boolean
  reasons?: string[]
}

export interface StandardsVersion {
  version: number
  status: 'draft' | 'active' | 'superseded' | 'reverted' | 'rejected'
  sha256: string
  source_path: string
  source_commit: string
  source_base: string | null
  proposed_by: string | null
  imported_by: string | null
  imported_at: string | null
  activated_by: string | null
  activated_at: string | null
  single_owner: boolean
  flagged: boolean
  ended_by: string | null
  ended_at: string | null
  sandbox_seen: string | null
  refusals: StandardsRefusal[]
  fails_on_source: string[]
  /** `kept`, `flagged` or `owner_decision` once the numbers said so. */
  result: string | null
  origin: StandardsOrigin
  /** What the platform recorded when it wrote the draft: an observation. */
  origin_evidence: Record<string, unknown> | null
  /** The proposing agent's own words: a claim, shown apart. */
  origin_claim: string | null
  reverts_version: number | null
  flagged_at: string | null
  measurement: StandardsMeasurement | null
  standards?: CompanyStandard[]
  raw?: string
}

export interface StandardsMeasuring {
  unverifiable_tolerance: number
  company_tolerance: number | null
  default_tolerance: number
  tolerance_range: [number, number]
  min_deliveries: number
  blocked_tolerance: number
  sprints: number
}

/** `GET /v1/companies/{id}/standards`: the catalogue, the company's set in force and how it is measured. */
export interface CompanyStandardsState {
  company_id: number
  /** The fixed catalogue, as `GET /v1/standards` gives it. */
  catalogue: unknown
  in_force: StandardsVersion | null
  measuring: StandardsMeasuring
  every_delivery: { commands: { command: string; folder?: string }[]; deprecation: string; migrated: boolean }
}

// Any member reads; a Manager imports or migrates; only a signed-in Owner activates, rejects, deactivates or sets the tolerance.
export const companyStandardsEndpoints = (http: Http) => ({
  getCompanyStandards: (companyId: number) =>
    http.get<CompanyStandardsState>(`/v1/companies/${companyId}/standards`),

  listStandardsVersions: (companyId: number) =>
    http.get<{ versions: StandardsVersion[] }>(`/v1/companies/${companyId}/standards/versions`),

  getStandardsVersion: (companyId: number, version: number) =>
    http.get<StandardsVersion>(`/v1/companies/${companyId}/standards/versions/${version}`),

  importStandards: (companyId: number) =>
    http.post<StandardsVersion>(`/v1/companies/${companyId}/standards/import`, {}),

  migrateEveryDelivery: (companyId: number) =>
    http.post<StandardsVersion>(`/v1/companies/${companyId}/standards/every_delivery/migrate`, {}),

  activateStandards: (companyId: number, version: number, singleOwnerReason?: string) =>
    http.post<StandardsVersion>(
      `/v1/companies/${companyId}/standards/versions/${version}/activate`,
      singleOwnerReason ? { single_owner_reason: singleOwnerReason } : {},
    ),

  rejectStandards: (companyId: number, version: number) =>
    http.post<StandardsVersion>(`/v1/companies/${companyId}/standards/versions/${version}/reject`, {}),

  deactivateStandards: (companyId: number) =>
    http.post<{ company_id: number; deactivated: StandardsVersion | null }>(`/v1/companies/${companyId}/standards/deactivate`, {}),

  setStandardsTolerance: (companyId: number, tolerance: number | null) =>
    http.put<{ company_id: number; measuring: StandardsMeasuring }>(`/v1/companies/${companyId}/standards/tolerance`, {
      unverifiable_tolerance: tolerance,
    }),
})
