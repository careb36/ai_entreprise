import i18n from '../i18n'
import { serverTextLine, wordedParams } from './serverText'

export type AgentFsmState = 'idle' | 'active' | 'waiting' | 'error'

export type GlassroomTaskPhase =
  | 'queued'
  | 'claimed'
  | 'context'
  | 'memory_retrieved'
  | 'execution'
  | 'deliverable'
  | 'artifact_generation'
  | 'qa_handoff'
  | 'qa_review'
  | 'qa_approved'
  | 'rework'
  | 'retry'
  | 'restart_recovery'
  | 'blocked_recovery'
  | 'quality_gate'
  | 'qa_gate'
  | 'implementation_complete'
  | 'kickoff_complete'
  | 'unknown'

export interface TaskTelemetry {
  id?: number
  title?: string
  status?: string
  phase?: GlassroomTaskPhase
  reworkCount?: number
  reworkLimit?: number
}

interface AgentEventBase {
  eventId: string
  timestamp: string
  rawType: string
  semanticType: string
  source: string
  task?: TaskTelemetry
}

export interface AgentNodeStartEvent extends AgentEventBase {
  kind: 'nodeStart'
  agentRole: string
  nodeName: string
  status: string
}

export interface AgentNodeEndEvent extends AgentEventBase {
  kind: 'nodeEnd'
  agentRole: string
  nodeName: string
  /** The event's own (localized) message, when it carries one. */
  summary?: string
}

export interface AgentNodeErrorEvent extends AgentEventBase {
  kind: 'nodeError'
  agentRole: string
  nodeName: string
  error: string
}

export interface AgentMessageEvent extends AgentEventBase {
  kind: 'agentMessage'
  agentRole: string
  content: string
}

export interface AgentSystemEvent extends AgentEventBase {
  kind: 'system'
  content: string
}

export interface AgentRetrospectiveEvent extends AgentEventBase {
  kind: 'retrospective'
  completionRate: number
  doneTasks: number
  totalTasks: number
  reworkCycles: number
  blockedTasks: number
  qaFailures: number
}

export type AgentEvent =
  | AgentNodeStartEvent
  | AgentNodeEndEvent
  | AgentNodeErrorEvent
  | AgentMessageEvent
  | AgentSystemEvent
  | AgentRetrospectiveEvent

function coerceTimestamp(value: unknown): string {
  return typeof value === 'string' && value.trim().length > 0
    ? value
    : new Date().toISOString()
}

function coerceRole(value: unknown, fallback = 'System'): string {
  return typeof value === 'string' && value.trim().length > 0 ? value : fallback
}

function coerceText(value: unknown, fallback = ''): string {
  return typeof value === 'string' && value.trim().length > 0 ? value : fallback
}

function coerceNumber(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim().length > 0) {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : undefined
  }
  return undefined
}

/**
 * The event's text in the interface language: the backend sends a fixed
 * message as `message_key` and `message_params` beside its English `message`,
 * which stays the fallback for a key this build does not know.
 */
function localizedMessage(raw: Record<string, unknown>): string {
  const key = coerceText(raw.message_key)
  if (!key || !i18n.exists(key, wordedParams(raw.message_params))) return ''
  // A board text said live too (a pause, a delivery) has its quote as well (`lib/serverText.ts`).
  if (key.startsWith('serverText.')) return serverTextLine(raw, '')
  return i18n.t(key, wordedParams(raw.message_params))
}

function extractMessage(raw: Record<string, unknown>): string {
  return localizedMessage(raw) || coerceText(raw.message, coerceText(raw.content, ''))
}

function extractTask(raw: Record<string, unknown>, fallbackTitle: string): TaskTelemetry | undefined {
  const id = coerceNumber(raw.task_id ?? raw.backlog_item_id)
  const title = coerceText(raw.task, fallbackTitle)
  const status = coerceText(raw.task_status, coerceText(raw.status))
  const phase = coerceText(raw.phase, 'unknown') as GlassroomTaskPhase
  const reworkCount = coerceNumber(raw.rework_count)
  const reworkLimit = coerceNumber(raw.rework_limit)

  if (id === undefined && !title && !status && phase === 'unknown' && reworkCount === undefined && reworkLimit === undefined) {
    return undefined
  }

  return {
    id,
    title: title || undefined,
    status: status || undefined,
    phase,
    reworkCount,
    reworkLimit,
  }
}

function semanticTypeFor(raw: Record<string, unknown>, explicitType: string): string {
  const semantic = coerceText(raw.semantic_type)
  if (semantic) return semantic

  switch (explicitType) {
    case 'connected':
      return 'stream.connected'
    case 'agent_start':
      return 'task.started'
    case 'agent_complete':
      return 'task.completed'
    case 'error':
      return 'task.error'
    case 'status':
      return 'task.status'
    case 'message':
      return 'agent.message'
    default:
      return 'stream.unknown'
  }
}

export function normalizeSSEEvent(raw: Record<string, unknown>): AgentEvent | null {
  const timestamp = coerceTimestamp(raw.timestamp)
  const explicitType = coerceText(raw.type)
  const semanticType = semanticTypeFor(raw, explicitType)
  const role = coerceRole(raw.role, coerceRole(raw.agent))
  const task = coerceText(raw.task, extractMessage(raw))
  const message = extractMessage(raw)
  const taskTelemetry = extractTask(raw, task)
  const base = {
    eventId: coerceText(raw.event_id, crypto.randomUUID()),
    timestamp,
    rawType: explicitType || 'message',
    semanticType,
    source: coerceText(raw.source, 'backend'),
    task: taskTelemetry,
  }

  if (semanticType === 'stream.connected' || explicitType === 'connected') {
    const sprintId = coerceText(raw.sprint_id, 'current')
    return {
      ...base,
      kind: 'system',
      content: i18n.t('glassroom.events.connected', { sprint: sprintId }),
    }
  }

  if (explicitType === 'agent_start') {
    return {
      ...base,
      kind: 'nodeStart',
      agentRole: role,
      nodeName: task || 'task',
      status: message || `${role} started`,
    }
  }

  if (explicitType === 'agent_complete') {
    return {
      ...base,
      kind: 'nodeEnd',
      agentRole: role,
      nodeName: task || 'task',
      summary: message || undefined,
    }
  }

  if (explicitType === 'error') {
    return {
      ...base,
      kind: 'nodeError',
      agentRole: role,
      nodeName: task || 'task',
      error: message || 'Unknown error',
    }
  }

  if (semanticType === 'sprint.retrospective' || explicitType === 'retrospective') {
    const retro = (raw.retro as Record<string, unknown>) || {}
    return {
      ...base,
      kind: 'retrospective',
      completionRate: typeof retro.completion_rate === 'number' ? retro.completion_rate : 0,
      doneTasks: typeof retro.done_tasks === 'number' ? retro.done_tasks : 0,
      totalTasks: typeof retro.total_tasks === 'number' ? retro.total_tasks : 0,
      reworkCycles: typeof retro.rework_cycles === 'number' ? retro.rework_cycles : 0,
      blockedTasks: typeof retro.blocked_tasks === 'number' ? retro.blocked_tasks : 0,
      qaFailures: typeof retro.qa_failures === 'number' ? retro.qa_failures : 0,
    }
  }

  if (explicitType === 'status') {
    const shouldSurfaceAsNodeStart = role !== 'System' || semanticType.startsWith('task.')

    if (semanticType === 'task.memory_retrieved' || semanticType === 'kickoff.memory_retrieved') {
      return {
        ...base,
        kind: 'system',
        content: message || i18n.t('glassroom.events.memory_retrieved_fallback'),
      }
    }

    if (shouldSurfaceAsNodeStart && role !== 'System') {
      return {
        ...base,
        kind: 'nodeStart',
        agentRole: role,
        nodeName: task || 'status',
        status: message || task || i18n.t('glassroom.events.status_fallback', { agent: role }),
      }
    }
    return {
      ...base,
      kind: 'system',
      content: message || task || i18n.t('glassroom.events.system_status_fallback'),
    }
  }

  if (explicitType === 'message') {
    return {
      ...base,
      kind: 'agentMessage',
      agentRole: role,
      content: message || task,
    }
  }

  if (message && role !== 'System') {
    return {
      ...base,
      kind: 'agentMessage',
      agentRole: role,
      content: message,
    }
  }

  if (message) {
    return {
      ...base,
      kind: 'system',
      content: message,
    }
  }

  return null
}

const ROLE_COLOR_SEQUENCE = [
  'bg-info-subtle text-info border-info/40',
  'bg-success-subtle text-success border-success/40',
  'bg-warning-subtle text-warning border-warning/40',
  'bg-danger-subtle text-danger border-danger/40',
  'bg-info-subtle text-info border-info/40',
  'bg-success-subtle text-success border-success/40',
]

export function assignRolePalette(palettes: Record<string, string>, role: string): string {
  if (palettes[role]) return palettes[role]

  const normalizedRole = role.trim().toLowerCase()
  const seededPalettes: Record<string, string> = {
    po: 'bg-accent-subtle text-accent border-accent/40',
    productowner: 'bg-accent-subtle text-accent border-accent/40',
    architect: 'bg-accent-subtle text-accent border-accent/40',
    scrummaster: 'bg-accent-subtle text-accent border-accent/40',
    dev: 'bg-info-subtle text-info border-info/40',
    developer: 'bg-info-subtle text-info border-info/40',
    qa: 'bg-success-subtle text-success border-success/40',
    devops: 'bg-warning-subtle text-warning border-warning/40',
    system: 'bg-neutral-emphasis/15 text-fg border-border-strong/30',
  }

  const seeded = seededPalettes[normalizedRole]
  if (seeded) return seeded

  const nextIndex = Object.keys(palettes).length % ROLE_COLOR_SEQUENCE.length
  return ROLE_COLOR_SEQUENCE[nextIndex]
}