import type { Http } from './client'
import type { AccessReviewReminder, EmergencyChange } from './duties'

/** What a message does in the conversation between roles. */
export const MESSAGE_KINDS = ['question', 'answer', 'handoff', 'request', 'decision', 'escalation', 'retrospective', 'proposal'] as const
export type MessageKind = typeof MESSAGE_KINDS[number]

/** The code of a text the platform wrote (`contracts/text_codes.py`), worded by `lib/serverText.ts`; absent on any other text. */
export interface CodedText {
  message_key?: string | null
  message_params?: Record<string, unknown> | null
  message_quote?: string | null
  /** The code of the quote, when it is a sentence of the platform too (a check's observation a gate quotes). */
  message_quote_code?: CodedText | null
}

/** One message between the company's agents. A claim, never evidence. */
export interface AgentMessage extends CodedText {
  id: number
  sprint_id: number | null
  backlog_item_id: number | null
  task_title: string | null
  from_name: string
  from_role: string
  /** null: the whole team. */
  to_role: string | null
  kind: MessageKind
  body: string
  created_at: string | null
}

export interface MessageFilters {
  sprint_id?: number
  backlog_item_id?: number
  kind?: MessageKind
  limit?: number
}

export type ProcedureStatus = 'proposed' | 'active' | 'rejected' | 'retired'
/** The role name of procedures every role follows. */
export const ALL_ROLES = 'All'
/** The role name of the procedures DevOps reads when it resolves a sprint's merge conflict. */
export const CONFLICT_RESOLVER = 'ConflictResolver'

/** A resolver procedure's numbers over a window, read from the integration rows (issue #781). */
export interface ResolverShares {
  sprints: number
  attempts: number
  committed_share: number | null
  held_share: number | null
  reverted_share: number | null
}

/** The board's numbers before a procedure (baseline) or after it (outcome). */
export interface ProcedureMetrics {
  sprints: number
  tasks: number
  rework_per_task: number
  blocked_rate: number
  /** On outcomes: kept, reverted, unmeasured, superseded, restored or retired. */
  result?: string
  by?: number | string
  /** A resolver procedure's outcome: measured on the conflict metrics, not the board's. */
  measured_by?: 'conflict_metrics'
  conflicts_before?: ResolverShares
  conflicts_after?: ResolverShares
}

export interface Procedure {
  id: number
  role: string
  title: string
  body: string
  status: ProcedureStatus
  version: number
  supersedes_id: number | null
  proposed_by: string
  rationale: string | null
  source_sprint_id: number | null
  baseline: ProcedureMetrics | null
  outcome: ProcedureMetrics | null
  decided_by: string | null
  created_at: string | null
  decided_at: string | null
  retired_at: string | null
}

/** A task blocked until a person acts: the worker will not move it on its own. */
export interface InboxBlockedTask extends CodedText {
  id: number
  title: string
  assignee: string | null
  sprint_id: number
  sprint_name: string
  sprint_status: string
  reason: string
  /** The ScrumMaster's answer to the escalation, when it gave one: a claim for the person to weigh. */
  triage: { decision: 'retry' | 'person'; why: string; brief: string } | null
  frozen: boolean
  /** Approved by QA but high risk: waits for a person to accept it (mark it done) or send it back. */
  risk_hold?: boolean
  /** A step only the Owner takes that the app can run (issue #701): the action's name. */
  owner_action?: string | null
  updated_at: string | null
}

export interface InboxProposal {
  id: number
  role: string
  title: string
  proposed_by: string
  source_sprint_id: number | null
  created_at: string | null
}

/** Everything the company needs a person for. */
export interface Inbox {
  blocked_tasks: InboxBlockedTask[]
  proposals: InboxProposal[]
  pending_runs: number
  /** Requests waiting in the intake queue (issue #532); counted in `total`. */
  intake_pending?: number
  /** Sprints whose work waits for the company's run window (issue #736): shown, not counted in `total`. */
  run_window_waiting?: { sprint_id: number; sprint_name: string; until: string; until_local: string; timezone: string }[]
  /** What the Owner can run from the app (issue #701): listed for an Owner only, not counted in `total`. */
  owner_actions?: { name: string; issue: number }[]
  /** Emergency changes waiting for another person's after-the-fact approval (issue #831); counted in `total`. */
  emergency_changes?: EmergencyChange[]
  /** The access review while due or missed, for a signed-in Owner only (issue #831); not counted in `total`. */
  access_review?: AccessReviewReminder | null
  total: number
}

export const messageEndpoints = (api: Http) => ({
  getMessages: (companyId: number, filters: MessageFilters = {}) => {
    const params: Record<string, string | number> = { company_id: companyId }
    for (const [key, value] of Object.entries(filters)) {
      if (value !== undefined) params[key] = value
    }
    return api.get<{ messages: AgentMessage[] }>('/v1/messages', params)
  },

  getInbox: (companyId: number) =>
    api.get<Inbox>('/v1/inbox', { company_id: companyId }),

  getProcedures: (companyId: number) =>
    api.get<{ procedures: Procedure[] }>('/v1/procedures', { company_id: companyId }),

  createProcedure: (data: { company_id: number; role: string; title: string; body: string }) =>
    api.post<Procedure>('/v1/procedures', data),

  decideProcedure: (procedureId: number, decision: 'adopt' | 'reject' | 'retire') =>
    api.post<Procedure>(`/v1/procedures/${procedureId}/${decision}`, {}),
})
