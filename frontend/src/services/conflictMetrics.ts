/**
 * A company's merge-conflict metrics (issue #781, point 7):
 * `GET /v1/companies/{id}/integration/conflict_metrics`. The backend reads
 * them from its recorded integrations only (`services/release/conflict_metrics.py`):
 * what git and the daemon answered, never an agent's message, so every number
 * is an observation. Reverts are the daemon's ancestry check of each committed
 * resolution at the sprint's later integrations.
 */
import { useQuery } from '@tanstack/react-query'
import { api } from './api'

export interface ConflictMetricsSprint {
  sprint_id: number
  integrations: number
  conflicts: number
  resolved_without_person: number
}

export interface ConflictMetrics {
  company_id: number
  measured_from: string
  sprints_integrated: number
  conflicts: number
  /** None when no sprint was integrated. */
  conflicts_per_sprint: number | null
  resolved_without_person: number
  resolved_without_person_share: number | null
  deterministic_resolutions: number
  /** DevOps attempts by the daemon's verdict. */
  agent_attempts: Record<string, number>
  agent_resolutions: {
    committed: number
    held: number
    kept: number
    awaiting: number
    /** Held over held and kept; none before one settled. */
    held_share: number | null
  }
  /** Committed agent resolutions by the daemon's ancestry check at later integrations. */
  reverted: {
    reverted: number
    in_history: number
    unobserved: number
    /** Reverted over reverted and still in history; none before one was observed. */
    share: number | null
  }
  reverted_how?: string
  per_sprint: ConflictMetricsSprint[]
}

export const conflictMetricsApi = {
  get: (companyId: number) =>
    api.get<ConflictMetrics>(`/v1/companies/${companyId}/integration/conflict_metrics`),
}

/** A share as a whole percentage, or null when there is nothing to divide. */
export function percent(share: number | null | undefined): number | null {
  return share === null || share === undefined ? null : Math.round(share * 100)
}

export function useConflictMetrics(companyId: number | null) {
  return useQuery({
    queryKey: ['company', companyId ?? 0, 'conflict-metrics'] as const,
    queryFn: () => conflictMetricsApi.get(companyId!),
    enabled: companyId !== null,
  })
}
