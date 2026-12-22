/**
 * A sprint's integration plan (`GET /v1/sprints/{id}/integration`, Viewer,
 * `services/release/integration.py`): the integration branch, the task branches in
 * the order they merge, and the dependencies that point outside the sprint;
 * the latest integration and the state of its reviews.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, fetchApi } from './api'
import type { IntegrationReviewState } from './integrationReviews'

export interface IntegrationTaskBranch {
  task_id: number
  title: string
  status: string
  branch: string
}

export interface UnmetDependency {
  task_id: number
  missing_dependency: number
}

export interface SprintIntegrationPlan {
  sprint_id: number
  sprint_name: string
  integration_branch: string
  task_branches: IntegrationTaskBranch[]
  merge_order: number[]
  unmet_dependencies: UnmetDependency[]
  /** The latest integration, as the daemon answered; none before the first. */
  latest: IntegrationRow | null
  /** The latest integration's reviews (`services/release/integration_review.py`). */
  review?: IntegrationReviewState
  /** The latest integration and the earlier ones, newest first. */
  history?: IntegrationHistoryEntry[]
}

/** Where the latest integration was published (`integration_publish.record_publication`). */
export interface IntegrationPublication {
  provider: string | null
  branch: string
  base: string
  commit: string
  /** Only an https URL is kept by the backend. */
  url: string | null
  how: string
  updated: boolean
  published_by: string
}

/** The local merge of the latest integration (`local_merge.record_integration_merge`). */
export interface IntegrationLocalMerge {
  merged_by: string
  merged_at: string
  commit?: string
  base?: string
}

/** What the daemon observed when it put a DevOps resolution in place (`conflict_resolution.resolve`). */
export interface ResolutionObserved {
  commit: string | null
  /** The daemon held it: every check passed but it drops lines it named, so a person decides. */
  held?: boolean
  problems: string[]
  file_checks: ResolutionFileCheck[]
}

/** A line the daemon observed lost that the resolver had named, with the resolver's reason. */
export interface ResolutionDrop {
  side: 'ours' | 'theirs'
  line: string
  reason: string
}

/** One file's checks; the fields after `problems` come from daemons that measure them. */
export interface ResolutionFileCheck {
  path: string | null
  ok: boolean | null
  problems: string[] | null
  /** The text outside the conflict regions is git's merge, byte for byte. */
  outside_unchanged?: boolean | null
  /**
   * Tests either side holds (named with their suites, counted) and how many the
   * resolution kept; null when not a test file. `unverifiable` says why they
   * could not be counted, and the resolution was then refused.
   */
  tests?: { required: number | null; kept: number | null; missing: string[]; unverifiable?: string | null } | null
  dropped?: ResolutionDrop[]
  /** Lines each side added that the resolution lost, as the daemon observed them. */
  lost?: Partial<Record<'ours' | 'theirs', string[]>>
}

/** What the resolver proposed: a claim, never written unless the daemon committed it. */
export interface ResolutionClaim {
  files: { path: string; regions: (string | null)[] }[]
  drops: (ResolutionDrop & { path: string })[]
  truncated: boolean
}

export const RESOLUTION_STATUSES = ['committed', 'needs_person', 'refused', 'unusable', 'failed', 'checks_failed'] as const

/**
 * One DevOps attempt at an integration's conflict (issue #781,
 * `details["resolutions"]`). The resolver's answer (and a refusal's reason) is
 * a claim; `observed` is what the daemon checked, and only `committed` means
 * the daemon committed it.
 */
export interface ConflictResolution {
  resolver: string
  branch: string | null
  task_id: number | null
  files: string[] | null
  status: string
  reason?: string
  claim?: ResolutionClaim
  observed?: ResolutionObserved
  /** A person's acceptance of a held resolution, and what the daemon observed then (issue #781). */
  accepted?: ResolutionAcceptance
}

/**
 * A Manager accepted the lines a `needs_person` resolution drops: the daemon
 * checked the proposal again and committed it only when it dropped exactly
 * those (`status` `committed`), else nothing was written (`not_committed`).
 */
export interface ResolutionAcceptance {
  status: 'committed' | 'not_committed'
  by: string
  by_user_id: number | null
  at: string
  /** Segregation of duties' outcome: separated, exception, emergency, not_held or unattributed. */
  sod: string
  observed: ResolutionObserved
  /** The person's edit of the proposal before accepting it: their claim, with the platform's hash. */
  edit?: ResolutionEditRecord
}

/** A person's edit of a held proposal, as the note keeps it (`resolution_edit.record_of`). */
export interface ResolutionEditRecord {
  by: string
  files: { path: string; regions: string[] }[]
  drops: (ResolutionDrop & { path: string })[]
  /** Computed by the platform over what it sent to the daemon. */
  sha256: string
}

/** What a person sends to edit a held proposal: each region's text, and the lines it drops with a reason. */
export interface ResolutionEditAsked {
  files: { path: string; regions: string[] }[]
  drops: (ResolutionDrop & { path: string })[]
}

/** An earlier integration in the plan's history, newest first. */
/** One check on an integration's merged tree (`integration_checks.summary`): the daemon's exit status, the backend's reading. */
export interface MergedTreeCheck {
  /** tests, typecheck, lint, check or install. */
  check: string
  folder: string
  command: string | null
  exit_code: number | null
  /** pass, refuted or unverifiable. */
  outcome: string
  observation: string
  output_sha256?: string | null
  /** The same check at the base, when the merged tree had errors only in files the sprint did not change. */
  baseline?: { commit: string | null; outcome: string; exit_code: number | null; new_count?: number | null; output_sha256?: string | null }
}

/** A lock file in conflict (issue #1014): regenerated by the daemon in the sandbox, or why not; all of it the daemon's observation. */
export interface IntegrationLockFile {
  branch: string | null
  path: string
  /** regenerated, waiting (for the merge's other files) or person. */
  state: string
  reason?: string | null
  observed?: { command: string; exit_code?: number | null; sha256_before: string; sha256_after: string | null } | null
}

export interface IntegrationHistoryEntry {
  id: number
  status: string
  trigger: string
  commit: string | null
  created_at: string
  resolutions?: ConflictResolution[]
  lock_files?: IntegrationLockFile[]
  /** The suite, type check and lint on its merged tree, observed (issue #781). */
  checks?: MergedTreeCheck[]
  /** Why the type check and lint did not run, when known. */
  checks_note?: string | null
}

/** One integration as the backend stored it; the fields the page reads. */
export interface IntegrationRow {
  id: number
  status: string
  commit: string | null
  branch: string
  base: string
  publication?: IntegrationPublication | null
  /** ``auto_publish``: whether the sprint's draft request opened on its own after the close, and why not. */
  details?: { local_merge?: IntegrationLocalMerge; auto_publish?: { status: string; reason: string } } | null
}

/** A push and the daemon's suite take time: as long as the backend waits for the daemon, plus a margin. */
const ACTION_TIMEOUT_MS = 180_000

const action = <T,>(sprintId: number, path: string, body: Record<string, unknown> = {}) =>
  fetchApi<T>(`/v1/sprints/${sprintId}/${path}`, { method: 'POST', body: JSON.stringify(body), once: true, timeoutMs: ACTION_TIMEOUT_MS })

export const integrationApi = {
  plan: (sprintId: number) => api.get<SprintIntegrationPlan>(`/v1/sprints/${sprintId}/integration`),
  /** Manager: merge the done task branches now and run the suite on the result. */
  integrate: (sprintId: number) => action<{ id: number; status: string }>(sprintId, 'integrate'),
  /** Manager, forge policy `publish`: push the integration branch and open the sprint's request. */
  publish: (sprintId: number) => action<IntegrationRow>(sprintId, 'integration/publish'),
  /** Manager, not the sprint's requester (segregation of duties), unless as an emergency change with a reason (issue #831): merge locally, push nothing. */
  merge: (sprintId: number, emergencyReason: string | null = null) =>
    action<IntegrationRow>(sprintId, 'integration/merge', emergencyReason ? { emergency_reason: emergencyReason } : {}),
}

export const integrationKey = (sprintId: number) => ['sprint-integration', sprintId] as const

/** What accepting a held resolution answers: the acceptance kept, and the integration that ran after it. */
export interface AcceptedResolution {
  accepted: ResolutionAcceptance
  integration: { id: number; status: string } | null
  integration_error?: string
}

/**
 * Manager, not the sprint's requester (segregation of duties), unless as an
 * emergency change: accept the lines a held DevOps resolution drops (issue #781),
 * as DevOps wrote it or with the person's `edit`, which the daemon checks
 * again. Refreshes the plan and its history.
 */
export function useAcceptResolution(sprintId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ integrationId, index, emergencyReason, edit }: {
      integrationId: number; index: number; emergencyReason: string | null; edit?: ResolutionEditAsked
    }) =>
      action<AcceptedResolution>(sprintId, `integration/${integrationId}/resolutions/${index}/accept`, {
        ...(emergencyReason ? { emergency_reason: emergencyReason } : {}),
        ...(edit ? { edit } : {}),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: integrationKey(sprintId) }),
  })
}

/** Integrate or publish; each refreshes the plan, the reviews and the diff (all under the plan's key). */
export function useIntegrationAction(sprintId: number, kind: 'integrate' | 'publish') {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => integrationApi[kind](sprintId) as Promise<unknown>,
    onSuccess: () => client.invalidateQueries({ queryKey: integrationKey(sprintId) }),
  })
}

/** The local merge, with an emergency reason or null (issue #831); refreshes the same. */
export function useIntegrationMerge(sprintId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (emergencyReason: string | null) => integrationApi.merge(sprintId, emergencyReason),
    onSuccess: () => client.invalidateQueries({ queryKey: integrationKey(sprintId) }),
  })
}
