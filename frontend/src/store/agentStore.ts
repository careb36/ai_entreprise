import { create } from 'zustand'
import { api } from '../services/api'
import { type GlassroomStream, openGlassroomStream } from '../services/api/stream'
import i18n from '../i18n'
import { parseTimestamp } from '../lib/kanban'
import { createFrameBatcher, mergeByTime } from './streamBatch'
import {
  type AgentEvent,
  type AgentFsmState,
  type TaskTelemetry,
  type AgentRetrospectiveEvent,
  normalizeSSEEvent,
  assignRolePalette,
} from '../lib/agentEvents'

export interface AgentMessage {
  id: string
  eventId?: string
  timestamp: string
  rawType?: string
  semanticType?: string
  source?: string
  agent: string
  role?: string
  task?: string
  taskId?: number
  taskStatus?: string
  taskPhase?: string
  reworkCount?: number
  reworkLimit?: number
  preview?: string
  content: string
  type: 'message' | 'action' | 'status' | 'error' | 'agent_start' | 'agent_complete'
}

/** Per-agent live state derived from normalized AgentEvents (pixel-agents FSM pattern). */
export interface AgentLiveState {
  role: string
  fsmState: AgentFsmState
  currentActivity: string  // last formatted status from nodeStart
  color: string            // Tailwind color token (from assignRolePalette)
  lastSeen: string         // ISO timestamp
  lastTaskTitle?: string
  lastTaskId?: number
  lastSemanticType?: string
}

function taskMetaFromTelemetry(task?: TaskTelemetry) {
  return {
    taskId: task?.id,
    taskStatus: task?.status,
    taskPhase: task?.phase,
    reworkCount: task?.reworkCount,
    reworkLimit: task?.reworkLimit,
  }
}

/**
 * *messages* with *message* in the place its own time gives it: the backend
 * replays a sprint's history task by task, and live events arrive after it,
 * so the order they arrive in is not the order they happened in. Equal or
 * unreadable times keep the arrival order.
 */
export function insertByTime(messages: AgentMessage[], message: AgentMessage): AgentMessage[] {
  const at = parseTimestamp(message.timestamp)
  let index = messages.length
  if (at !== null) {
    while (index > 0) {
      const before = parseTimestamp(messages[index - 1].timestamp)
      if (before === null || before <= at) break
      index -= 1
    }
  }
  return [...messages.slice(0, index), message, ...messages.slice(index)]
}

export interface SprintRetro {
  completionRate: number
  doneTasks: number
  totalTasks: number
  reworkCycles: number
  blockedTasks: number
  qaFailures: number
  receivedAt: string
}

interface AgentStore {
  messages: AgentMessage[]
  agentStates: Record<string, AgentLiveState>   // keyed by agentRole
  rolePalettes: Record<string, string>           // role → Tailwind color token
  isConnected: boolean
  connectionError: string | null
  sprintId: string | null
  lastRetro: SprintRetro | null

  addMessage: (message: AgentMessage) => void
  applyAgentEvent: (event: AgentEvent) => void
  setConnected: (connected: boolean) => void
  setConnectionError: (error: string | null) => void
  setSprintId: (sprintId: string | null) => void
  clearMessages: () => void
  connect: (sprintId: string) => void
  disconnect: () => void
}

import {
  SSE_RECONNECT_DELAY_MS,
  SSE_MAX_RECONNECT_DELAY_MS,
  SSE_MAX_RECONNECT_ATTEMPTS,
  MAX_MESSAGES,
} from '../lib/constants'

const RECONNECT_DELAY_MS     = SSE_RECONNECT_DELAY_MS
const MAX_RECONNECT_ATTEMPTS = SSE_MAX_RECONNECT_ATTEMPTS
const MAX_RECONNECT_DELAY_MS = SSE_MAX_RECONNECT_DELAY_MS

let activeEventSource: GlassroomStream | null = null
// The ids of the events shown since the last fresh connection (see addMessage).
const seenEventIds = new Set<string>()
let reconnectTimer: ReturnType<typeof setTimeout> | null = null
let reconnectAttempt = 0
let connectionToken = 0

function clearReconnectTimer() {
  if (!reconnectTimer) return
  clearTimeout(reconnectTimer)
  reconnectTimer = null
}

function closeActiveEventSource() {
  if (!activeEventSource) return
  activeEventSource.close()
  activeEventSource = null
}

type LiveSlice = Pick<AgentStore, 'agentStates' | 'rolePalettes' | 'lastRetro'>

function liveCopy(state: LiveSlice): LiveSlice {
  return {
    agentStates: { ...state.agentStates },
    rolePalettes: { ...state.rolePalettes },
    lastRetro: state.lastRetro,
  }
}

/** *event* applied to *live*, a copy the caller owns (see applyAgentEvent). */
function applyEventTo(live: LiveSlice, event: AgentEvent): void {
  const palettes = live.rolePalettes
  const agentStates = live.agentStates

  const upsertRole = (role: string, patch: Partial<AgentLiveState>) => {
    const color = assignRolePalette(palettes, role)
    palettes[role] = color
    const defaults: AgentLiveState = {
      role,
      fsmState: 'idle',
      currentActivity: '',
      color,
      lastSeen: new Date().toISOString(),
      lastTaskTitle: undefined,
      lastTaskId: undefined,
      lastSemanticType: undefined,
    }
    agentStates[role] = Object.assign(
      defaults,
      agentStates[role] ?? {},
      patch,
      { lastSeen: event.timestamp || new Date().toISOString() },
    )
  }

  switch (event.kind) {
    case 'nodeStart':
      upsertRole(event.agentRole, {
        fsmState: 'active',
        currentActivity: event.status,
        lastTaskTitle: event.task?.title ?? event.nodeName,
        lastTaskId: event.task?.id,
        lastSemanticType: event.semanticType,
      })
      break
    case 'nodeEnd':
      upsertRole(event.agentRole, {
        fsmState: 'waiting',
        currentActivity: '',
        lastTaskTitle: event.task?.title ?? event.nodeName,
        lastTaskId: event.task?.id,
        lastSemanticType: event.semanticType,
      })
      break
    case 'nodeError':
      upsertRole(event.agentRole, {
        fsmState: 'error',
        currentActivity: event.error,
        lastTaskTitle: event.task?.title ?? event.nodeName,
        lastTaskId: event.task?.id,
        lastSemanticType: event.semanticType,
      })
      break
    case 'agentMessage':
      upsertRole(event.agentRole, {
        fsmState: 'active',
        currentActivity: event.content.slice(0, 60),
        lastTaskTitle: event.task?.title,
        lastTaskId: event.task?.id,
        lastSemanticType: event.semanticType,
      })
      break
    // 'system' events don't map to a specific role
    case 'retrospective': {
      const retro = event as AgentRetrospectiveEvent
      live.lastRetro = {
        completionRate: retro.completionRate,
        doneTasks: retro.doneTasks,
        totalTasks: retro.totalTasks,
        reworkCycles: retro.reworkCycles,
        blockedTasks: retro.blockedTasks,
        qaFailures: retro.qaFailures,
        receivedAt: retro.timestamp,
      }
      break
    }
  }
}

/** One streamed event: what it changes in the agents' state, and what it shows. */
interface StreamItem {
  event?: AgentEvent
  message?: AgentMessage
}

/**
 * Whether *message* is shown: the backend replays the sprint's history on
 * every connection, with the same event ids each time, so after a
 * reconnection what is already shown is not shown again.
 */
function admit(message: AgentMessage): boolean {
  if (!message.eventId) return true
  if (seenEventIds.has(message.eventId)) return false
  seenEventIds.add(message.eventId)
  return true
}

function capped(messages: AgentMessage[]): AgentMessage[] {
  return messages.length > MAX_MESSAGES ? messages.slice(-MAX_MESSAGES) : messages
}

export const useAgentStore = create<AgentStore>((set, get) => {
  // The stream's events wait here and reach the store together, once per
  // animation frame (streamBatch.ts): the history replayed on every
  // connection is one change to the store, not one per event.
  const streamQueue = createFrameBatcher<StreamItem>((items) => {
    const shown = items.flatMap(item => (item.message && admit(item.message) ? [item.message] : []))
    const events = items.flatMap(item => (item.event ? [item.event] : []))
    if (shown.length === 0 && events.length === 0) return
    set((state) => {
      const live = liveCopy(state)
      for (const event of events) applyEventTo(live, event)
      return { ...live, messages: capped(mergeByTime(state.messages, shown)) }
    })
  })

  // An EventSource cannot send an Authorization header: with authentication
  // required the stream takes a short-lived ticket for the sprint, fetched
  // anew for every connection and reconnection. Without one (no login, or the
  // request failed) the stream is tried as is, and refuses when it must.
  const connectWithTicket = (sprintId: string, token: number) => {
    clearReconnectTimer()
    closeActiveEventSource()
    void api.getStreamTicket(sprintId)
      .then(({ ticket }) => ticket, () => null)
      .then((ticket) => {
        if (token !== connectionToken) return
        openConnection(sprintId, token, ticket)
      })
  }

  const openConnection = (sprintId: string, token: number, ticket: string | null) => {
    clearReconnectTimer()
    closeActiveEventSource()

    const eventSource = openGlassroomStream(sprintId, ticket)
    activeEventSource = eventSource

    eventSource.onopen = () => {
      if (token !== connectionToken || activeEventSource !== eventSource) {
        eventSource.close()
        return
      }
      reconnectAttempt = 0
      set({ isConnected: true, connectionError: null, sprintId })
    }

    eventSource.onmessage = (event) => {
      if (token !== connectionToken || activeEventSource !== eventSource) return

      try {
        const raw = JSON.parse(event.data) as Record<string, unknown>
        if (raw.ping) return

        const normalized = normalizeSSEEvent(raw)
        if (normalized) {
          const taskMeta = taskMetaFromTelemetry(normalized.task)
          const messageBase = {
            id: String(raw.id || normalized.eventId || crypto.randomUUID()),
            eventId: normalized.eventId,
            timestamp: normalized.timestamp,
            rawType: normalized.rawType,
            semanticType: normalized.semanticType,
            source: normalized.source,
            ...taskMeta,
          }

          let message: AgentMessage | undefined
          if (normalized.kind === 'nodeStart') {
            message = {
              ...messageBase,
              agent: normalized.agentRole || 'System',
              role: normalized.agentRole || 'System',
              task: normalized.task?.title || normalized.nodeName,
              content: normalized.status,
              type: 'agent_start',
            }
          } else if (normalized.kind === 'nodeEnd') {
            message = {
              ...messageBase,
              agent: normalized.agentRole || 'System',
              role: normalized.agentRole || 'System',
              task: normalized.task?.title || normalized.nodeName,
              content:
                normalized.summary ||
                i18n.t('glassroom.events.agent_complete', {
                  agent: normalized.agentRole || 'System',
                  task: normalized.nodeName,
                }),
              type: 'agent_complete',
            }
          } else if (normalized.kind === 'agentMessage') {
            message = {
              ...messageBase,
              agent: normalized.agentRole || 'System',
              role: normalized.agentRole || 'System',
              task: normalized.task?.title || (typeof raw.task === 'string' ? raw.task : undefined),
              preview: typeof raw.preview === 'string' ? raw.preview : undefined,
              content: normalized.content,
              type: 'message',
            }
          } else if (normalized.kind === 'nodeError') {
            message = {
              ...messageBase,
              agent: normalized.agentRole || 'System',
              role: normalized.agentRole || 'System',
              task: normalized.task?.title || normalized.nodeName,
              content: i18n.t('glassroom.events.node_error', {
                node: normalized.nodeName,
                error: normalized.error,
              }),
              type: 'error',
            }
          } else if (normalized.kind === 'system') {
            message = {
              ...messageBase,
              id: normalized.eventId || crypto.randomUUID(),
              agent: 'System',
              task: normalized.task?.title,
              content: normalized.content,
              type: 'status',
            }
          }
          streamQueue.push({ event: normalized, message })
          return
        }

        streamQueue.push({ message: {
          id: String(raw.id || crypto.randomUUID()),
          eventId: typeof raw.event_id === 'string' ? raw.event_id : undefined,
          timestamp: String(raw.timestamp || new Date().toISOString()),
          rawType: typeof raw.type === 'string' ? raw.type : undefined,
          semanticType: typeof raw.semantic_type === 'string' ? raw.semantic_type : undefined,
          source: typeof raw.source === 'string' ? raw.source : undefined,
          agent: String(raw.agent || 'System'),
          role: typeof raw.role === 'string' ? raw.role : undefined,
          task: typeof raw.task === 'string' ? raw.task : undefined,
          taskId: typeof raw.task_id === 'number' ? raw.task_id : undefined,
          taskStatus: typeof raw.task_status === 'string' ? raw.task_status : undefined,
          taskPhase: typeof raw.phase === 'string' ? raw.phase : undefined,
          reworkCount: typeof raw.rework_count === 'number' ? raw.rework_count : undefined,
          reworkLimit: typeof raw.rework_limit === 'number' ? raw.rework_limit : undefined,
          preview: typeof raw.preview === 'string' ? raw.preview : undefined,
          content: String(raw.content || JSON.stringify(raw)),
          type:
            raw.type === 'agent_start' ||
            raw.type === 'agent_complete' ||
            raw.type === 'action' ||
            raw.type === 'status' ||
            raw.type === 'error' ||
            raw.type === 'message'
              ? raw.type
              : 'message',
        } })
      } catch (error) {
        console.error('Failed to parse SSE message:', error)
      }
    }

    eventSource.onerror = () => {
      if (token !== connectionToken || activeEventSource !== eventSource) {
        eventSource.close()
        return
      }

      // What arrived before the drop is shown now, not after the reconnection.
      streamQueue.flush()
      closeActiveEventSource()
      set({ isConnected: false })

      if (reconnectAttempt >= MAX_RECONNECT_ATTEMPTS) {
        set({
          connectionError: i18n.t('apiErrors.stream.gaveUp', { count: MAX_RECONNECT_ATTEMPTS }),
        })
        return
      }

      const delay = Math.min(
        RECONNECT_DELAY_MS * 2 ** reconnectAttempt,
        MAX_RECONNECT_DELAY_MS,
      )
      reconnectAttempt += 1
      set({
        connectionError: i18n.t('apiErrors.stream.reconnecting', { count: Math.round(delay / 1000) }),
      })

      reconnectTimer = setTimeout(() => {
        if (token !== connectionToken) return
        connectWithTicket(sprintId, token)
      }, delay)
    }
  }

  return {
    messages: [],
    agentStates: {},
    rolePalettes: {},
    isConnected: false,
    connectionError: null,
    sprintId: null,
    lastRetro: null,

    addMessage: (message) => {
      if (!admit(message)) return
      set((state) => ({ messages: capped(insertByTime(state.messages, message)) }))
    },

    /**
     * Drive per-agent FSM state from a normalized AgentEvent.
     * Adapted from pixel-agents' hookEventHandler dispatch (markAgentWaiting,
     * handlePreToolUse, handleStop, etc.) — collapsed to a Zustand reducer.
     */
    applyAgentEvent: (event: AgentEvent) => {
      set((state) => {
        const live = liveCopy(state)
        applyEventTo(live, event)
        return live
      })
    },

    setConnected: (connected) => set({ isConnected: connected }),
    setConnectionError: (error) => set({ connectionError: error }),
    setSprintId: (sprintId) => set({ sprintId }),
    clearMessages: () => {
      // What the previous connection queued belongs to what is cleared.
      streamQueue.drop()
      seenEventIds.clear()
      set({ messages: [], agentStates: {}, rolePalettes: {}, lastRetro: null })
    },

    connect: (sprintId) => {
      const token = ++connectionToken
      get().clearMessages()
      reconnectAttempt = 0
      clearReconnectTimer()
      closeActiveEventSource()
      set({ isConnected: false, sprintId, connectionError: null })
      connectWithTicket(sprintId, token)
    },

    disconnect: () => {
      // What arrived before leaving is kept, as it was when each event was
      // published on arrival; the next connect() clears it.
      streamQueue.flush()
      connectionToken += 1
      reconnectAttempt = 0
      clearReconnectTimer()
      closeActiveEventSource()
      set({ isConnected: false, sprintId: null, connectionError: null })
    },
  }
})
