import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Bot, ChevronRight, Copy, PencilLine, Save, Trash2 } from 'lucide-react'
import type { ManagedAgent, ModelCatalogEntry } from '../../services/api'
import { draftFromAgent, isDraftDirty, type AgentDraft } from './drafts'
import { ActivityRow } from './ActivityRow'
import { DraftFields } from './DraftFields'
import { ConfigHistory } from './ConfigHistory'
import { useRoleLabel } from '../../lib/sprintTeam'
import { Badge, Button } from '../../components/ui'

export function AgentCard({
  agent,
  models,
  saving,
  deleting,
  expanded,
  confirmingDelete,
  readOnly,
  onToggleExpand,
  onSave,
  onDelete,
  onDuplicate,
}: {
  agent: ManagedAgent
  models: ModelCatalogEntry[]
  saving: boolean
  deleting: boolean
  expanded: boolean
  confirmingDelete: boolean
  readOnly: boolean
  onToggleExpand: () => void
  onSave: (agentId: number, draft: AgentDraft) => void
  onDelete: (agentId: number) => void
  onDuplicate: (agent: ManagedAgent) => void
}) {
  const { t } = useTranslation()
  const roleLabel = useRoleLabel()
  const [draft, setDraft] = useState<AgentDraft>(() => draftFromAgent(agent))

  useEffect(() => {
    setDraft(draftFromAgent(agent))
  }, [agent])

  const dirty = isDraftDirty(draft, agent)
  const modelInfo = models.find(model => model.id === agent.model)

  const name = agent.name || t('agentsConfig.unnamedAgent')

  return (
    <li className={expanded ? 'bg-canvas/40' : ''}>
      <div className="flex items-start gap-2 px-3 py-2.5 transition-colors hover:bg-surface-hover/40 motion-reduce:transition-none">
        <button
          type="button"
          onClick={onToggleExpand}
          aria-expanded={expanded}
          className="flex min-w-0 flex-1 items-start gap-2.5 rounded-sm text-left"
        >
          <ChevronRight
            size={14}
            aria-hidden="true"
            className={`mt-0.5 flex-shrink-0 text-fg-muted transition-transform motion-reduce:transition-none ${expanded ? 'rotate-90 text-accent' : ''}`}
          />
          <Bot size={14} aria-hidden="true" className="mt-0.5 flex-shrink-0 text-fg-muted" />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="truncate text-sm font-semibold text-fg">{name}</span>
              <span className="chip">{agent.role ? roleLabel(agent.role) : '—'}</span>
              <span className="text-meta">{agent.seniority}</span>
              <span className="text-fg-muted" aria-hidden="true">·</span>
              {agent.model
                ? <span className="truncate font-mono text-xs text-fg">{agent.model}</span>
                : <span className="text-xs text-fg-muted">{t('agentsConfig.defaultForRole')}</span>}
              {modelInfo && <Badge>{modelInfo.tier}</Badge>}
              {dirty && <Badge tone="warning" icon={PencilLine}>{t('agentsConfig.unsaved')}</Badge>}
            </div>
            <ActivityRow activity={agent.activity} className="mt-1" />
          </div>
        </button>
        {!readOnly && (
          <div className="flex flex-shrink-0 items-center gap-1">
            <Button variant="ghost" size="sm" icon={Copy} onClick={() => onDuplicate(agent)} title={t('agentsConfig.duplicateTooltip')}>
              <span className="sr-only sm:not-sr-only">{t('agentsConfig.duplicate')}</span>
            </Button>
            <Button variant={confirmingDelete ? 'danger' : 'ghost'} size="sm" icon={Trash2} onClick={() => onDelete(agent.id)} loading={deleting}>
              {/* On a phone the icon alone, until the press that asks to confirm. */}
              <span className={confirmingDelete ? '' : 'sr-only sm:not-sr-only'}>
                {confirmingDelete ? t('agentsConfig.deleteConfirm') : t('agentsConfig.delete')}
              </span>
            </Button>
          </div>
        )}
      </div>

      {expanded && (
        <div className="space-y-4 border-t border-surface-700 px-3 py-3 sm:pl-10">
          <fieldset disabled={readOnly} className="min-w-0">
            <DraftFields draft={draft} setDraft={setDraft} models={models} />
          </fieldset>

          {!readOnly && <div className="flex flex-wrap items-center justify-between gap-3 border-t border-surface-700 pt-3">
            <span className={`text-xs ${dirty ? 'text-warning' : 'text-fg-muted'}`}>
              {dirty ? t('agentsConfig.dirtyHint') : t('agentsConfig.cleanHint')}
            </span>
            <div className="flex items-center gap-2">
              {dirty && (
                <Button size="sm" onClick={() => setDraft(draftFromAgent(agent))}>{t('agentsConfig.discard')}</Button>
              )}
              <Button variant="primary" size="sm" icon={Save} loading={saving} disabled={!dirty} onClick={() => onSave(agent.id, draft)}>
                {saving ? t('agentsConfig.saving') : t('agentsConfig.save')}
              </Button>
            </div>
          </div>}

          <ConfigHistory agentId={agent.id} companyId={agent.company_id} readOnly={readOnly} />
        </div>
      )}
    </li>
  )
}
