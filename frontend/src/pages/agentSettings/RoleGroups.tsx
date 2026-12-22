import { useTranslation } from 'react-i18next'
import type { ManagedAgent, ModelCatalogEntry } from '../../services/api'
import { ChevronRight } from 'lucide-react'
import { CountPill, Panel } from '../../components/ui'
import { useRoleLabel } from '../../lib/sprintTeam'
import type { AgentDraft } from './drafts'
import { AgentCard } from './AgentCard'

/**
 * The agents grouped by role, one panel per role, each collapsible. When no
 * role has more than one agent the grouping only repeats each card's role
 * chip, so the agents are one list instead. The choice is the company's
 * (`grouped`, from every agent, before search and filter): a filter never
 * switches the layout, which would remount the cards and drop a draft.
 */
export function RoleGroups({
  grouped, orderedRoles, groupedByRole, collapsedRoles, toggleRoleCollapse, models, expandedAgents, confirmingDeleteId,
  readOnly, isSaving, isDeleting, toggleAgentExpand, handleSave, handleDeleteRequest, handleDuplicate,
}: {
  /** Whether some role has more than one agent, counted over every agent, not the filtered ones. */
  grouped: boolean
  orderedRoles: string[]
  groupedByRole: Record<string, ManagedAgent[]>
  collapsedRoles: Set<string>
  toggleRoleCollapse: (role: string) => void
  models: ModelCatalogEntry[]
  expandedAgents: Set<number>
  confirmingDeleteId: number | null
  readOnly: boolean
  isSaving: (agentId: number) => boolean
  isDeleting: (agentId: number) => boolean
  toggleAgentExpand: (agentId: number) => void
  handleSave: (agentId: number, draft: AgentDraft) => void
  handleDeleteRequest: (agentId: number) => void
  handleDuplicate: (agent: ManagedAgent) => void
}) {
  const { t } = useTranslation()
  const roleLabel = useRoleLabel()
  const card = (agent: ManagedAgent) => (
    <AgentCard
      key={agent.id}
      agent={agent}
      models={models}
      expanded={expandedAgents.has(agent.id)}
      confirmingDelete={confirmingDeleteId === agent.id}
      readOnly={readOnly}
      saving={isSaving(agent.id)}
      deleting={isDeleting(agent.id)}
      onToggleExpand={() => toggleAgentExpand(agent.id)}
      onSave={handleSave}
      onDelete={handleDeleteRequest}
      onDuplicate={handleDuplicate}
    />
  )
  if (!grouped) {
    return (
      <Panel>
        <ul className="data-list" aria-label={t('agentsConfig.currentAgents')}>
          {orderedRoles.flatMap(role => groupedByRole[role]).map(card)}
        </ul>
      </Panel>
    )
  }
  return (
    <div className="space-y-3">
      {orderedRoles.map(role => {
        const groupAgents = groupedByRole[role]
        const isCollapsed = collapsedRoles.has(role)
        return (
          <Panel
            key={role}
            title={
              <button
                type="button"
                onClick={() => toggleRoleCollapse(role)}
                aria-expanded={!isCollapsed}
                className="group flex items-center gap-1.5 rounded-sm text-left"
              >
                <ChevronRight
                  size={14}
                  aria-hidden="true"
                  className={`text-fg-muted transition-transform group-hover:text-fg motion-reduce:transition-none ${isCollapsed ? '' : 'rotate-90'}`}
                />
                {roleLabel(role)}
              </button>
            }
            count={<CountPill count={groupAgents.length} label={t('agentsConfig.agentCount', { count: groupAgents.length })} />}
          >
            {!isCollapsed && (
              <ul className="data-list">
                {groupAgents.map(card)}
              </ul>
            )}
          </Panel>
        )
      })}
    </div>
  )
}
