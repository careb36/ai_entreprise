/**
 * A company's acknowledgements of a weaker guarantee (`routers/acknowledgements.py`):
 * agent code on the host, or a deployment without delivery tests. Sprints do
 * not start without the ones the configuration needs. Every member reads
 * them; an Owner records and withdraws them, and each ends on a date.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './api'

export type AcknowledgementKind = 'host_sandbox' | 'tests_off'
export const ACKNOWLEDGEMENT_KINDS: AcknowledgementKind[] = ['host_sandbox', 'tests_off']
/** The backend's limits (`services/platform/acknowledgements.py`), checked before sending; it checks again. */
export const MIN_REASON = 10
export const DURATIONS = [7, 30, 60, 90]
export const DEFAULT_DAYS = 30

export interface Acknowledgement {
  id: number
  kind: AcknowledgementKind
  reason: string
  recorded_by: string
  recorded_at: string
  expires_at: string
  withdrawn_by: string | null
  withdrawn_at: string | null
  in_force: boolean
  /** Close to its end, as the backend decides it. */
  expires_soon: boolean
}

export interface AcknowledgementState {
  company_id: number
  required: AcknowledgementKind[]
  missing: { kind: AcknowledgementKind; means: string }[]
  in_force: Acknowledgement[]
  history: Acknowledgement[]
}

const path = (companyId: number) => `/v1/companies/${companyId}/acknowledgements`
const key = (companyId: number | null) => ['acknowledgements', companyId] as const

/** Those of a kind in force: a renewal leaves the earlier one in force too. */
export function inForce(state: AcknowledgementState, kind: AcknowledgementKind): Acknowledgement[] {
  return state.history.filter(row => row.kind === kind && row.in_force)
    .sort((a, b) => b.expires_at.localeCompare(a.expires_at))
}

export function useAcknowledgements(companyId: number) {
  return useQuery({ queryKey: key(companyId), queryFn: () => api.get<AcknowledgementState>(path(companyId)) })
}

export function useRecordAcknowledgement(companyId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { kind: AcknowledgementKind; reason: string; days: number }) =>
      api.post<AcknowledgementState>(path(companyId), body),
    onSuccess: data => client.setQueryData(key(companyId), data),
  })
}

/** Withdraws every one given: the kind counts as acknowledged while any is in force. */
export function useWithdrawAcknowledgements(companyId: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (ids: number[]) => {
      for (const id of ids) await api.delete<AcknowledgementState>(`${path(companyId)}/${id}`)
    },
    onSettled: () => client.invalidateQueries({ queryKey: key(companyId) }),
  })
}
