import { useTranslation } from 'react-i18next'
import { Layers, Loader2 } from 'lucide-react'
import type { IntegrationState, PauseKind } from '../../services/api'
import type { AgentIdentity } from './identity'
import type { ActiveAgent } from './liveStatus'
import { AgentAvatar } from './atoms'
import { SprintStatusBadge } from '../ui/SprintStatusBadge'

// ── Left column: the sprint's status and the agents who wrote ─────────────────

export function LeftSidebar({
  scope, status, integrationState, pauseReason, pauseKind, activeAgents, onlineAgents,
}: {
  sprintId: string
  scope?: string
  status?: string
  integrationState?: IntegrationState
  pauseReason?: string | null
  pauseKind?: PauseKind | null
  activeAgents: ActiveAgent[]
  onlineAgents: AgentIdentity[]
}) {
  const { t } = useTranslation()
  const working = new Set(activeAgents.map(agent => agent.identity.key))

  return (
    <div className="w-full border-r lg:border-r border-b lg:border-b-0 border-border bg-canvas flex flex-col lg:min-h-0 lg:w-auto lg:min-w-0">
      {/* The sprint's status (its name is in the top bar) */}
      <div className="border-b border-border p-3">
        <h3 className="mb-1.5 text-sm font-semibold text-fg">{t('glassroom.sprintStatusTitle')}</h3>
        <div className="flex flex-wrap items-center gap-2">
          {status && <SprintStatusBadge status={status} integrationState={integrationState} />}
          {scope && (
            <span className="inline-flex items-center gap-1 text-xs font-medium text-fg-muted" title={t('glassroom.scopeTitle')}>
              <Layers size={12} aria-hidden="true" /> {t('glassroom.scopeValue', { size: scope })}
            </span>
          )}
        </div>
        {status === 'paused' && (
          <p className="mt-1.5 text-xs leading-snug text-warning">
            {t(`workControl.pauseKind.${pauseKind ?? (pauseReason ? 'other' : 'person')}.title`)}
          </p>
        )}
      </div>

      {/* Active agents */}
      <div className="py-2 lg:flex-1 lg:min-h-0 lg:overflow-y-auto">
        <h3 className="mb-1 px-3 text-sm font-semibold text-fg">{t('glassroom.agentsTitle')}</h3>
        {onlineAgents.length === 0 ? (
          <p className="px-3 py-2 text-xs text-fg-subtle">{t('glassroom.waitingAgents')}</p>
        ) : (
          onlineAgents.map(identity => {
            const isActive = working.has(identity.key)
            return (
              <div
                key={identity.key}
                className="flex items-center gap-2 px-3 py-1.5"
              >
                <AgentAvatar identity={identity} size="sm" />
                <span className={`text-xs font-medium ${identity.color} flex-1 truncate`}>
                  {identity.label}
                </span>
                {isActive
                  ? <span className="inline-flex shrink-0 items-center gap-1 text-xs text-success">
                      <Loader2 size={12} aria-hidden="true" className="animate-spin motion-reduce:animate-none" />
                      {t('glassroom.agentState.working')}
                    </span>
                  : <span className="shrink-0 text-xs text-fg-subtle">{t('glassroom.agentState.idle')}</span>
                }
              </div>
            )
          })
        )}
      </div>
    </div>
  )
}
