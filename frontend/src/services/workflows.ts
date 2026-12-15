/**
 * A task's workflow, read-only (`GET /v1/tasks/{id}/workflow`, Viewer;
 * docs/WORKFLOWS.md, slice 1, issue #829): the definition that applies (with
 * nothing configured, the built-in for the task's kind or the default, which
 * equal today's loop), its sha256 as the backend computed it, the budgets the
 * loop applies and what the task used, each step's state in the latest
 * attempt with the events, runs and Verification it rests on, and the
 * terminal guard's reading (backend `services/loop/workflow_view.py`).
 *
 * Every state, verdict and reason here is the server's; the browser never
 * computes one (docs/contexts/frontend.md, "Every verdict is the server's").
 */
import { useQuery } from '@tanstack/react-query'
import { api } from './api'

export type StepState =
  | 'pending'
  | 'running'
  | 'done'
  | 'sent_back'
  | 'blocked'
  | 'waiting'
  | 'not_needed'
  | 'not_projected'

export type GuardState = 'closed' | 'closing' | 'waiting' | 'needs_person' | 'refused' | 'discarded'

/** What a step produces: a claim, an observation, a decision or a record, never two at once. */
export interface ProducedItem {
  item: string
  nature: 'claim' | 'observation' | 'decision' | 'record'
}

export interface WorkflowStep {
  key: string
  type: string
  after: string[]
  config: Record<string, unknown>
  ready_set: number
  actor: string
  produces: ProducedItem[]
  may_decide: string
  /** A step no company may remove (`verify`). */
  locked: boolean
  state: StepState
  event_ids: number[]
  run_ids: number[]
  verification_ids: number[]
  verdict?: string | null
  reviewer?: string | null
  failures?: number
  by?: string | null
  /** The record's own text (a gate's or a reviewer's), shown as written. */
  detail?: string | null
  tests?: { outcome: string | null; observation: string | null } | null
}

export interface WorkflowGuard {
  state: GuardState
  decision?: 'close' | 'person' | 'wait' | 'refuse'
  reasons?: string[]
  verdict?: string | null
  verification_id?: number | null
  /** Why a person must accept, as the platform's hold check or the recorded hold wrote it. */
  hold_reasons?: string[]
  hold_source?: 'hold_check' | 'recorded' | 'not_read' | 'unavailable'
  event?: string
  closed_by?: { event_id: number | null; actor: string | null; kind: string | null }
}

export interface Refusal {
  reason: string
  step: string | null
  detail: string
}

export interface TaskWorkflow {
  task_id: number
  status: string
  source: 'builtin'
  resolved_from: 'builtin_kind' | 'builtin_default'
  binding: { point: string; column: string | null; kind: string | null }
  definition: { name: string; version: number; lifecycle: string; steps: unknown[] }
  definition_sha256: string
  validation: { valid: boolean; refusals: Refusal[]; notes: { note: string; detail: string }[] }
  delivery_tests: boolean
  pinned: null
  record_source: 'events' | 'comments'
  attempt: { number: number; open: boolean }
  limits: {
    rework: number
    rework_source: 'company' | 'deployment'
    rework_counting: 'shared' | 'per_source'
    review_failures: number
    ceiling: number
  }
  used: { reworks: number; review_failures: number }
  has_review: boolean
  steps: WorkflowStep[]
  guard: WorkflowGuard
}

export const workflowApi = {
  task: (taskId: number) => api.get<TaskWorkflow>(`/v1/tasks/${taskId}/workflow`),
}

/** Read when wanted: the guard reads the review stage's hold check on each call. */
export function useTaskWorkflow(taskId: number, enabled: boolean) {
  return useQuery({
    queryKey: ['task-workflow', taskId],
    queryFn: () => workflowApi.task(taskId),
    enabled,
  })
}
