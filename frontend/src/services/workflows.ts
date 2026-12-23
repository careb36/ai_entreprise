/**
 * Workflows (docs/WORKFLOWS.md, issue #829). A task's workflow, read-only (`GET /v1/tasks/{id}/workflow`, Viewer;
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
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from './api'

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

export interface ValidationNote {
  note: string
  detail: string
  code?: string
  params?: Record<string, unknown>
}

export interface Refusal {
  reason: string
  step: string | null
  detail: string
  /** For what the engine cannot run yet: the slice of docs/WORKFLOWS.md §7 that brings it (null: none plans it). */
  slice?: number | null
  /** What *detail* says, as a code with its values (`services/contracts/refusals.py`). */
  code?: string
  params?: Record<string, unknown>
}

/** The stored version a task runs, pinned when it started (slice 3), and whether the engine still vouches for it. */
export interface WorkflowPin {
  definition_id: number
  name: string
  version: number
  graph_sha256: string
  run_id: number
  state: 'running' | 'done' | 'refused'
  started_at: string
  check: { runs: boolean; reason?: string; detail?: string }
}

export interface TaskWorkflow {
  task_id: number
  status: string
  source: 'builtin' | 'stored'
  /** `pinned`: the version its run pinned; `bound` or `active`: the version it will pin once started, from a binding or by its kind. */
  resolved_from: 'builtin_kind' | 'builtin_default' | 'pinned' | 'active' | 'bound'
  /** The binding point it resolved from: `id` is null when no binding applies (slice 5). */
  binding: { point: string; column: string | null; kind: string | null; id?: number | null }
  definition: { name: string; version: number; lifecycle: string; steps: unknown[] }
  definition_sha256: string
  validation: { valid: boolean; refusals: Refusal[]; notes: ValidationNote[] }
  delivery_tests: boolean
  pinned: WorkflowPin | null
  record_source: 'events' | 'comments'
  attempt: { number: number; open: boolean }
  limits: {
    rework: number
    rework_source: 'company' | 'deployment' | 'workflow'
    rework_counting: 'shared' | 'per_source'
    review_failures: number
    review_failures_source?: 'default' | 'workflow'
    ceiling: number
  }
  /** `reworks_by_source`: each source's spent rework when the pin counts rework per source (slice 5), else null. */
  used: { reworks: number; review_failures: number; reworks_by_source?: Record<string, number> | null }
  has_review: boolean
  steps: WorkflowStep[]
  guard: WorkflowGuard
  /** Slice 8: the after-done workflow a close of this task runs (null: none is bound), and its runs. */
  after_done?: { applies: ReleaseApplies | null; runs: ReleaseRun[] }
}

/** The after-done or sprint workflow a binding puts in force (docs/WORKFLOWS.md §3.5, slice 8). */
export interface ReleaseApplies {
  binding_id: number
  kind: string | null
  definition_id: number
  name: string
  version: number
  graph_sha256: string
}

/** One step of an after-done or sprint run: its outcome is the platform's record, never a verdict on the task. */
export interface ReleaseRunStep {
  key: string
  type: string
  after: string[]
  state: 'pending' | 'done'
  outcome?: { outcome?: string; reason?: string | null; url?: string | null; integration_id?: number } & Record<string, unknown>
  finished_at?: string
}

/** A run of an after-done or sprint workflow, pinned when it started (slice 8). */
export interface ReleaseRun {
  id: number
  lifecycle: 'after_done' | 'sprint_close'
  name: string
  version: number
  graph_sha256: string
  /** The pinned graph still hashes to its sha256. */
  intact: boolean
  state: 'running' | 'done' | 'refused'
  reason: string | null
  steps: ReleaseRunStep[]
  started_at: string | null
  ended_at: string | null
}

/** `GET /v1/sprints/{id}/workflow`: the sprint workflow that applies at the close, and the sprint's runs. */
export interface SprintWorkflow {
  sprint_id: number
  source: 'builtin' | 'stored'
  applies: ReleaseApplies | null
  definition: WorkflowGraph
  definition_sha256: string
  runs: ReleaseRun[]
}

/** One stored version of a company's workflow (docs/WORKFLOWS.md §5, slice 2). */
export type WorkflowStatus = 'draft' | 'active' | 'retired' | 'rejected' | 'reverted'

/** What the numbers decided of a work version (slice 6): the platform's, never an agent's. */
export type WorkflowResult = 'kept' | 'reverted' | 'flagged' | 'unmeasured' | 'restored'

/** The board's numbers over a set of tasks, as the backend computed them. */
export interface WorkflowNumbers {
  tasks: number
  rework_per_task: number
  blocked_rate: number
  first_attempt_rate: number
}

export interface WorkflowValidation {
  valid: boolean
  refusals: Refusal[]
  notes: ValidationNote[]
  delivery_tests: boolean
  /** Stored when the version was drafted; computed by the backend, never sent by the browser. */
  graph_sha256: string
  computed_sha256: string
  /** The stored graph still matches its sha256. */
  intact: boolean
  /** Whether the task worker runs this version as written (slice 3); only a work version applies. */
  engine?: { applies: boolean; runs: boolean; refusals: Refusal[] }
  can_activate: boolean
}

export interface WorkflowGraphStep {
  key: string
  type: string
  after?: string[]
  config?: Record<string, unknown>
}

export interface WorkflowGraph {
  name: string
  version: number
  lifecycle: string
  applies_to?: { kind: string | null }
  steps: WorkflowGraphStep[]
  limits?: Record<string, unknown>
}

export interface WorkflowVersion {
  id: number
  company_id: number
  name: string
  version: number
  lifecycle: string
  status: WorkflowStatus
  graph_sha256: string
  supersedes_id: number | null
  created_by: string
  created_at: string | null
  activated_by: string | null
  activated_at: string | null
  deactivated_by: string | null
  deactivated_at: string | null
  valid: boolean
  can_activate: boolean
  graph?: WorkflowGraph
  validation?: WorkflowValidation
  /** Slice 6: the version this one's activation retired, which a revert brings back. */
  replaced_id?: number | null
  /** The numbers to beat, fixed at activation. */
  baseline?: (WorkflowNumbers & { sprint_ids: number[] }) | null
  /** The pinned tasks' numbers: running while `sprints` < `window`, then final. */
  measurement?: (WorkflowNumbers & { sprints: number; window: number; min_tasks: number; reasons?: string[] }) | null
  result?: WorkflowResult | null
  measured_at?: string | null
  /** Slice 6: who proposed this draft at a retrospective (`agent:ScrumMaster`), or null for a person's. */
  proposed_by?: string | null
  /** The agent's reason: a claim, shown as one. */
  proposal_claim?: string | null
  /** What the platform recorded beside it: the sprint, the version revised and the sprint's numbers. */
  proposal_evidence?: {
    sprint_id?: number | null
    revises_version?: number | null
    proposal_sha256?: string | null
    retrospective?: Record<string, number>
  } | null
}

export interface BuiltinWorkflow {
  name: string
  version: number
  lifecycle: string
  kind: string | null
  graph: WorkflowGraph
  graph_sha256: string
}

export interface StepTypeInfo {
  type: string
  actor: string
  lifecycles: string[]
  produces: ProducedItem[]
  consumes: ProducedItem[]
  may_decide: string
  locked: boolean
}

export interface CompanyWorkflows {
  company_id: number
  versions: WorkflowVersion[]
  builtins: BuiltinWorkflow[]
  step_types: StepTypeInfo[]
  delivery_tests: boolean
  /** True since slice 5: the engine reads bindings first. */
  bindings_read: boolean
  /** How the worker picks a stored version: a binding for the column and kind, else an unbound active work version by its task kind. */
  engine_runs?: 'active_by_kind' | 'bindings_then_active_by_kind'
  bindings?: WorkflowBinding[]
}

/**
 * A work workflow bound to a todo column, for one task kind or any (docs/WORKFLOWS.md §3.5, slice 5).
 * `board_column_id` null is the To do status's own column. Only a signed-in Owner binds or unbinds.
 */
export interface WorkflowBinding {
  id: number
  company_id: number
  point: string
  board_column_id: number | null
  column_label: string | null
  kind: string | null
  workflow_name: string
  /** The workflow has an active version: the binding applies to tasks claimed from now on. */
  in_force: boolean
  active_version: number | null
  created_by: string
  created_at: string | null
}

export interface NewBinding {
  /** `todo` (a work workflow), `done` (an after-done one) or `sprint_close` (a sprint one); slice 8. */
  point?: BindingPoint
  workflow_name: string
  board_column_id: number | null
  kind: string | null
}

export type BindingPoint = 'todo' | 'done' | 'sprint_close'

/** The lifecycle of the workflow each binding point takes. */
export const POINT_LIFECYCLE: Record<BindingPoint, string> = { todo: 'work', done: 'after_done', sprint_close: 'sprint_close' }

/** The validator's refusals a 409 carries beside its own reason; null for any failure that is not a workflow refusal. */
export function workflowRefusal(error: unknown): { refusals: Refusal[] } | null {
  if (!(error instanceof ApiError)) return null
  const data = error.data as { reason?: unknown; refusals?: Refusal[] } | undefined
  return typeof data?.reason === 'string' ? { refusals: data.refusals ?? [] } : null
}

export const workflowApi = {
  task: (taskId: number) => api.get<TaskWorkflow>(`/v1/tasks/${taskId}/workflow`),
  sprint: (sprintId: number) => api.get<SprintWorkflow>(`/v1/sprints/${sprintId}/workflow`),
  company: (companyId: number) => api.get<CompanyWorkflows>(`/v1/companies/${companyId}/workflows`),
  version: (id: number) => api.get<WorkflowVersion>(`/v1/workflows/${id}`),
  draft: (companyId: number, definition: unknown) =>
    api.post<WorkflowVersion>(`/v1/companies/${companyId}/workflows`, { definition }),
  revise: (id: number, definition: unknown) => api.post<WorkflowVersion>(`/v1/workflows/${id}/revise`, { definition }),
  validate: (id: number) => api.post<WorkflowValidation & { id: number; status: WorkflowStatus }>(`/v1/workflows/${id}/validate`),
  activate: (id: number) => api.post<WorkflowVersion>(`/v1/workflows/${id}/activate`),
  deactivate: (id: number) => api.post<WorkflowVersion>(`/v1/workflows/${id}/deactivate`),
  reject: (id: number) => api.post<WorkflowVersion>(`/v1/workflows/${id}/reject`),
  bind: (companyId: number, binding: NewBinding) =>
    api.post<WorkflowBinding>(`/v1/companies/${companyId}/workflow_bindings`, binding),
  unbind: (id: number) => api.delete<{ id: number; unbound: boolean }>(`/v1/workflow_bindings/${id}`),
}

const companyKey = (companyId: number | null) => ['company-workflows', companyId] as const
const versionKey = (id: number | null) => ['workflow-version', id] as const

/** The company's versions, the built-ins and the closed list of step types: any member reads them. */
export function useCompanyWorkflows(companyId: number | null) {
  return useQuery({
    queryKey: companyKey(companyId),
    queryFn: () => workflowApi.company(companyId as number),
    enabled: companyId !== null,
  })
}

/** One version with its graph and the validator's reading, read when a person opens it. */
export function useWorkflowVersion(id: number | null) {
  return useQuery({
    queryKey: versionKey(id),
    queryFn: () => workflowApi.version(id as number),
    enabled: id !== null,
  })
}

export type WorkflowAction =
  | { kind: 'draft'; definition: unknown }
  | { kind: 'revise'; id: number; definition: unknown }
  | { kind: 'activate' | 'deactivate' | 'reject'; id: number }

/** Every change: the backend decides who may (a Manager drafts, a signed-in Owner decides) and audits it. */
export function useWorkflowAction(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (action: WorkflowAction): Promise<WorkflowVersion> => {
      switch (action.kind) {
        case 'draft': return workflowApi.draft(companyId as number, action.definition)
        case 'revise': return workflowApi.revise(action.id, action.definition)
        case 'activate': return workflowApi.activate(action.id)
        case 'deactivate': return workflowApi.deactivate(action.id)
        case 'reject': return workflowApi.reject(action.id)
      }
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: companyKey(companyId) })
      void client.invalidateQueries({ queryKey: ['workflow-version'] })
    },
  })
}

/** The validator on a stored version today; writes nothing. */
export function useValidateWorkflow() {
  return useMutation({ mutationFn: (id: number) => workflowApi.validate(id) })
}

/** Read when wanted: the guard reads the review stage's hold check on each call. */
export function useTaskWorkflow(taskId: number, enabled: boolean) {
  return useQuery({
    queryKey: ['task-workflow', taskId],
    queryFn: () => workflowApi.task(taskId),
    enabled,
  })
}

/** The sprint's workflow and its runs, read when opened. */
export function useSprintWorkflow(sprintId: number, enabled: boolean) {
  return useQuery({
    queryKey: ['sprint-workflow', sprintId],
    queryFn: () => workflowApi.sprint(sprintId),
    enabled,
  })
}

export type BindingAction = { kind: 'bind'; binding: NewBinding } | { kind: 'unbind'; id: number }

/** Bind or unbind: the backend refuses anyone but a signed-in Owner, and audits it. */
export function useBindingAction(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (action: BindingAction): Promise<unknown> =>
      action.kind === 'bind' ? workflowApi.bind(companyId as number, action.binding) : workflowApi.unbind(action.id),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: companyKey(companyId) })
      void client.invalidateQueries({ queryKey: ['board-columns', companyId] })
    },
  })
}
