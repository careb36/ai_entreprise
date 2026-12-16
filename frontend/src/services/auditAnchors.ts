/**
 * Audit anchors (issue #542, docs/archive/design/AUDIT_ANCHORS.md): the head of the
 * company's audit chain recorded outside the factory (the company's webhook,
 * an RFC 3161 timestamping authority, a key the customer holds, a signed git
 * tag in the customer's repository, issue #830), and how much
 * of the chain those anchors cover. Viewers read the coverage; a Manager
 * anchors now and reads the settings; only an Owner changes them. Issue #872:
 * several timestamping authorities and a quorum of distinct authorities a
 * head needs to count as verified, and the chain checkpoints an Owner makes
 * from a verified anchor so older rows can be archived.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './api'

export type AnchorKind = 'webhook' | 'tsa' | 'customer_key' | 'git_tag'
export type AnchorState = 'verified' | 'claim' | 'pending' | 'undelivered' | 'mismatch'
export type CoverageStatus = 'empty' | 'no_anchors' | 'uncovered_tail' | 'covered' | 'anchor_mismatch'

export interface AnchorRow {
  id: number
  kind: AnchorKind
  seq: number
  chain_hash: string
  anchored_at: string
  reason: string
  status: string
  state: AnchorState
  problem: string | null
  external_ref: string | null
  gen_time: string | null
  tsa_cert_sha256: string | null
  /** Who vouches for a verified anchor: tsa:<certificate sha256> or a key's fingerprint. */
  authority?: string | null
  /** Its row was archived below a checkpoint: checked on its proof alone. */
  archived?: boolean
}

export type SegmentStrength = 'verified' | 'below_quorum' | 'claim'

export interface CheckpointRef {
  seq: number
  chain_hash: string
  anchor_id: number
  archived_through: number
}

export interface Checkpoint {
  id: number
  seq: number
  chain_hash: string
  anchor_id: number
  anchor_kind: AnchorKind | null
  authority: string
  verified_rows: number
  created_by: string
  created_at: string
  state: 'verified' | 'unverified'
  problem: string | null
}

export interface AnchorCoverage {
  company_id: number
  status: CoverageStatus
  head_seq: number
  covered_through: number
  verified_through: number
  segments: { from: number; to: number; strength: SegmentStrength; authorities?: string[] }[]
  uncovered: { from: number; to: number } | null
  failures: { anchor_id: number; kind: AnchorKind; seq: number; reason: string }[]
  anchors: AnchorRow[]
  /** How many distinct authorities a head needs, and those that verified one. */
  quorum?: number
  authorities?: string[]
  checkpoint?: CheckpointRef | null
}

export interface CustomerKey {
  fingerprint: string
  public_key: string
  added_at: string
  retired_at: string | null
}

export interface TsaAuthority {
  url: string
  cert_sha256: string
  added_at: string
  retired_at: string | null
}

export interface AnchorSettings {
  company_id: number
  enabled: boolean
  cadence_minutes: number
  publish_webhook: boolean
  webhook_configured: boolean
  tsa_url: string | null
  tsa_cert_sha256: string | null
  customer_keys: CustomerKey[]
  /** Sign a tag fabrique/audit/<seq> in the project's repository at each sprint close. */
  git_tag: boolean
  /** More RFC 3161 authorities beside tsa_url, each anchoring every head. */
  tsa_authorities?: TsaAuthority[]
  quorum?: number
  /** The coverage monitor's last state, and when it changed. */
  coverage_alert: 'covered' | 'stale' | 'mismatch' | 'empty' | null
  coverage_alert_at: string | null
  updated_by: string | null
  updated_at: string | null
}

/** Only the fields given are changed. */
export interface AnchorSettingsInput {
  enabled?: boolean
  cadence_minutes?: number
  publish_webhook?: boolean
  tsa_url?: string
  tsa_cert_pem?: string
  add_public_key?: string
  retire_fingerprint?: string
  git_tag?: boolean
  add_tsa_authority?: { url: string; cert_pem: string }
  retire_tsa_authority?: string
  quorum?: number
}

export const auditAnchorsApi = {
  coverage: (companyId: number) => api.get<AnchorCoverage>('/v1/audit/anchors', { company_id: companyId }),
  settings: (companyId: number) => api.get<AnchorSettings>('/v1/audit/anchors/settings', { company_id: companyId }),
  save: (companyId: number, data: AnchorSettingsInput) =>
    api.put<AnchorSettings>(`/v1/audit/anchors/settings?company_id=${companyId}`, data),
  anchorNow: (companyId: number) => api.post<{ queued: unknown[] }>(`/v1/audit/anchors?company_id=${companyId}`),
  checkpoints: (companyId: number) =>
    api.get<{ checkpoints: Checkpoint[] }>('/v1/audit/checkpoints', { company_id: companyId }),
  makeCheckpoint: (companyId: number, anchorId: number) =>
    api.post<Checkpoint>(`/v1/audit/checkpoints?company_id=${companyId}`, { anchor_id: anchorId }),
}

const coverageKey = (companyId: number | null) => ['audit-anchors', companyId] as const
const settingsKey = (companyId: number | null) => ['audit-anchor-settings', companyId] as const
const checkpointsKey = (companyId: number | null) => ['audit-checkpoints', companyId] as const

export function useAnchorCoverage(companyId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: coverageKey(companyId),
    queryFn: () => auditAnchorsApi.coverage(companyId as number),
    enabled: enabled && companyId !== null,
  })
}

export function useAnchorSettings(companyId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: settingsKey(companyId),
    queryFn: () => auditAnchorsApi.settings(companyId as number),
    enabled: enabled && companyId !== null,
  })
}

export function useSaveAnchorSettings(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (data: AnchorSettingsInput) => auditAnchorsApi.save(companyId as number, data),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: settingsKey(companyId) })
      client.invalidateQueries({ queryKey: coverageKey(companyId) })
    },
  })
}

export function useAnchorNow(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => auditAnchorsApi.anchorNow(companyId as number),
    onSuccess: () => client.invalidateQueries({ queryKey: coverageKey(companyId) }),
  })
}

export function useCheckpoints(companyId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: checkpointsKey(companyId),
    queryFn: () => auditAnchorsApi.checkpoints(companyId as number),
    enabled: enabled && companyId !== null,
  })
}

export function useMakeCheckpoint(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (anchorId: number) => auditAnchorsApi.makeCheckpoint(companyId as number, anchorId),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: checkpointsKey(companyId) })
      client.invalidateQueries({ queryKey: coverageKey(companyId) })
    },
  })
}
