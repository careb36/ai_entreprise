import { useTranslation } from 'react-i18next'
import type { SprintRetro } from '../../store/agentStore'
import { getAgent } from './identity'
import type { ActiveAgent } from './liveStatus'
import type {
  HealthPanelEntry, QuotaTelemetry, SprintTaskEntry, TaskAutonomyEntry,
} from './types'
import { AgentAvatar } from './atoms'
import {
  HealthPanel, QuotaTelemetryPanel, SprintRetroPanel, SprintTaskPanel, TaskAutonomyTree,
} from './panels'

// ── Right panel: agent detail ─────────────────────────────────────────────────

export function RightPanel({ sprintId, agentStates, activeAgents = [], sprintTasks, healthEntries, autonomyTree, quotaTelemetry, lastRetro }: {
  sprintId: string
  agentStates: Record<string, { role: string; fsmState: string; currentActivity: string; color: string; lastSeen: string; lastTaskTitle?: string; lastTaskId?: number; lastSemanticType?: string }>
  /** The runs in flight now, from the backend: the only source of "working". */
  activeAgents?: ActiveAgent[]
  sprintTasks: SprintTaskEntry[]
  healthEntries: HealthPanelEntry[]
  autonomyTree: TaskAutonomyEntry[]
  quotaTelemetry?: QuotaTelemetry
  lastRetro?: SprintRetro | null
}) {
  const { t } = useTranslation()
  // One row per agent (Dev and Developer are one), the system and the gates left out.
  const rows = new Map<string, { identity: ReturnType<typeof getAgent>; activity: string; lastTaskTitle?: string }>()
  for (const [role, state] of Object.entries(agentStates)) {
    const identity = getAgent(role)
    if (!identity.isAgent) continue
    rows.set(identity.key, { identity, activity: state.currentActivity, lastTaskTitle: state.lastTaskTitle })
  }
  const entries = [...rows.values()]

  return (
    <div className="w-full border-l lg:border-l border-t lg:border-t-0 border-border bg-canvas flex flex-col lg:min-h-0 lg:w-auto lg:min-w-0 overflow-visible lg:overflow-y-auto lg:overflow-x-hidden">
      <div className="border-b border-border px-3 py-2.5">
        <h2 className="text-sm font-semibold text-fg">{t('glassroom.liveStateTitle')}</h2>
      </div>

      <HealthPanel entries={healthEntries} />
      <SprintRetroPanel retro={lastRetro ?? null} />
      <QuotaTelemetryPanel quota={quotaTelemetry} />
      <SprintTaskPanel tasks={sprintTasks} sprintId={sprintId} />
      <TaskAutonomyTree tasks={autonomyTree} />

      <section className="shrink-0 space-y-px py-2">
        <h3 className="px-3 pb-1 text-sm font-semibold text-fg">{t('glassroom.agentActivityTitle')}</h3>
        {entries.length === 0 ? (
          <p className="px-3 py-2 text-xs text-fg-subtle">{t('glassroom.noAgentActivity')}</p>
        ) : (
          entries.map(({ identity, activity, lastTaskTitle }) => {
            const run = activeAgents.find(agent => agent.identity.key === identity.key)
            return (
              <div key={identity.key} className="px-3 py-2">
                <div className="flex items-center gap-2 mb-1">
                  <AgentAvatar identity={identity} size="sm" />
                  <span className={`text-xs font-semibold ${identity.color} truncate flex-1`}>
                    {identity.label}
                  </span>
                </div>
                <div className="ml-7">
                  <span className={`inline-block rounded border px-1.5 text-xs font-medium leading-5 ${
                    run ? 'border-success/30 bg-success-subtle text-success' : 'border-border bg-neutral-subtle text-fg-muted'
                  }`}>
                    {run
                      ? t(run.kind === 'review' ? 'glassroom.agentState.reviewing' : 'glassroom.agentState.working')
                      : t('glassroom.agentState.idle')}
                  </span>
                  {(run?.taskTitle || lastTaskTitle) && (
                    <p className="mt-1 break-words text-xs text-fg-muted">
                      {run?.taskTitle || lastTaskTitle}
                    </p>
                  )}
                  {activity && (
                    <p className="mt-0.5 line-clamp-2 break-words text-xs text-fg-subtle">
                      {t('glassroom.lastActivity', { text: activity })}
                    </p>
                  )}
                </div>
              </div>
            )
          })
        )}
      </section>

    </div>
  )
}
