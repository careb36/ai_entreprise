import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, Wand2 } from 'lucide-react'
import { useGenerateAgentPrompt } from '../../hooks/useQueries'
import type { ModelCatalogEntry } from '../../services/api'
import { useRoleLabel } from '../../lib/sprintTeam'
import type { AgentDraft } from './drafts'
import { AUTO_RECOMMENDED_MODEL_IDS, recommendModelForRole } from './recommendation'
import { COMMON_ROLES, SENIORITIES } from './display'
import { ModelSelector } from './ModelSelector'

export function DraftFields({
  draft,
  setDraft,
  models,
}: {
  draft: AgentDraft
  setDraft: React.Dispatch<React.SetStateAction<AgentDraft>>
  models: ModelCatalogEntry[]
}) {
  const { t } = useTranslation()
  const roleLabel = useRoleLabel()
  const id = useId()
  const generatePrompt = useGenerateAgentPrompt()
  const roleOptions = COMMON_ROLES.includes(draft.role) ? COMMON_ROLES : [draft.role, ...COMMON_ROLES]

  function handleRoleChange(nextRole: string) {
    setDraft(prev => {
      const recommendation = recommendModelForRole(models, nextRole, prev.seniority)
      // An empty model stays "Default for role"; only an auto-picked one is replaced.
      const shouldAutoRecommend = AUTO_RECOMMENDED_MODEL_IDS.has(prev.model)
      return {
        ...prev,
        role: nextRole,
        model: shouldAutoRecommend ? (recommendation.primary?.id || prev.model) : prev.model,
      }
    })
  }

  function handleSeniorityChange(nextSeniority: string) {
    setDraft(prev => {
      const recommendation = recommendModelForRole(models, prev.role, nextSeniority)
      // An empty model stays "Default for role"; only an auto-picked one is replaced.
      const shouldAutoRecommend = AUTO_RECOMMENDED_MODEL_IDS.has(prev.model)
      return {
        ...prev,
        seniority: nextSeniority,
        model: shouldAutoRecommend ? (recommendation.primary?.id || prev.model) : prev.model,
      }
    })
  }

  function handleGeneratePrompt() {
    generatePrompt.mutate(
      { role: draft.role, seniority: draft.seniority, specialty: draft.specialty, persona: draft.persona },
      { onSuccess: (res) => setDraft(prev => ({ ...prev, system_prompt: res.system_prompt })) },
    )
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div>
          <label htmlFor={`${id}-name`} className="input-label">{t('agentsConfig.name')}</label>
          <input
            id={`${id}-name`}
            className="input w-full"
            value={draft.name}
            onChange={e => setDraft(prev => ({ ...prev, name: e.target.value }))}
            placeholder={t('agentsConfig.name')}
          />
        </div>
        <div>
          <label htmlFor={`${id}-role`} className="input-label">{t('agentsConfig.role')}</label>
          <select
            id={`${id}-role`}
            className="select w-full"
            value={draft.role}
            onChange={e => handleRoleChange(e.target.value)}
          >
            {roleOptions.map(role => <option key={role} value={role}>{roleLabel(role)}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor={`${id}-seniority`} className="input-label">{t('agentsConfig.seniority')}</label>
          <select
            id={`${id}-seniority`}
            className="select w-full"
            value={draft.seniority}
            onChange={e => handleSeniorityChange(e.target.value)}
          >
            {SENIORITIES.map(level => <option key={level} value={level}>{level}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor={`${id}-specialty`} className="input-label">{t('agentsConfig.specialty')}</label>
          <input
            id={`${id}-specialty`}
            className="input w-full"
            value={draft.specialty}
            onChange={e => setDraft(prev => ({ ...prev, specialty: e.target.value }))}
            placeholder={t('agentsConfig.specialty')}
          />
        </div>
      </div>

      <ModelSelector draft={draft} setDraft={setDraft} models={models} />

      <div>
        <label htmlFor={`${id}-persona`} className="input-label">{t('agentsConfig.persona')}</label>
        <textarea
          id={`${id}-persona`}
          className="textarea w-full"
          rows={2}
          value={draft.persona}
          onChange={e => setDraft(prev => ({ ...prev, persona: e.target.value }))}
        />
      </div>

      <div>
        <div className="flex items-center justify-between mb-1">
          <label htmlFor={`${id}-prompt`} className="input-label mb-0">{t('agentsConfig.systemPrompt')}</label>
          <button
            type="button"
            onClick={handleGeneratePrompt}
            disabled={generatePrompt.isPending || !draft.role.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-accent/40 bg-accent-subtle px-2.5 py-1 text-xs font-semibold text-accent disabled:opacity-50 hover:bg-accent-subtle transition-colors"
          >
            {generatePrompt.isPending
              ? <><Loader2 size={11} className="animate-spin motion-reduce:animate-none" />{t('agentsConfig.generatingPrompt')}</>
              : <><Wand2 size={11} />{t('agentsConfig.generatePrompt')}</>
            }
          </button>
        </div>
        <textarea
          id={`${id}-prompt`}
          className="textarea w-full font-mono text-xs"
          rows={4}
          value={draft.system_prompt}
          onChange={e => setDraft(prev => ({ ...prev, system_prompt: e.target.value }))}
          placeholder={t('agentsConfig.systemPromptPlaceholder')}
        />
        {generatePrompt.isError && (
          <p className="mt-1 text-xs text-danger">{t('agentsConfig.generatePromptError')}</p>
        )}
      </div>

      <div>
        <label htmlFor={`${id}-budget`} className="input-label">{t('agentsConfig.tokenBudget')}</label>
        <div className="flex items-center gap-3">
          <input
            id={`${id}-budget`}
            type="range"
            min={100000}
            max={5000000}
            step={100000}
            className="flex-1 accent-accent-emphasis"
            value={draft.token_budget}
            onChange={e => setDraft(prev => ({ ...prev, token_budget: Number(e.target.value) }))}
          />
          <span className="w-24 text-right text-xs font-mono text-accent">{Math.round(draft.token_budget / 1000)}K</span>
        </div>
      </div>
    </div>
  )
}
