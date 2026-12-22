import { useTranslation } from 'react-i18next'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { Bot, Factory, Pencil, RefreshCw, TriangleAlert } from 'lucide-react'
import type { GitWorkflowChoice } from '../../services/workControl'
import { useAuthStore } from '../../store/useAuthStore'
import { StartChoice } from '../../components/SprintControls'
import { GitSetupChoice, gitChoiceFor } from '../../components/GitWorkflowPanel'
import { RemoteSyncChoice, type RemoteChoice } from '../../components/RemoteSyncChoice'
import {
  DEFAULT_TIER, SENIORITIES, TIER_META, localizedAutonomy, localizedRoles,
} from './constants'
import type { Agent, ModelInfo } from './types'
import { AUTONOMY_ICONS } from './icons'
import { ProjectCard } from './ProjectCard'
import type { ProjectFolder } from './useProjectFolder'
import { Spinner } from '../../components/ui'

/** One summary group: its title, the way back to its step, and what was chosen there. */
function Summary({ title, onEdit, editLabel, children }: { title: ReactNode; onEdit: () => void; editLabel: string; children: ReactNode }) {
  return (
    <section className="rounded-lg border border-surface-700 bg-surface-950/30">
      <div className="flex items-center justify-between gap-3 border-b border-surface-700 px-3 py-1.5">
        <h3 className="text-sm font-semibold text-fg">{title}</h3>
        <button type="button" onClick={onEdit} className="btn-tool h-7 px-2 text-accent hover:text-accent">
          <Pencil size={12} aria-hidden="true" />{editLabel}
        </button>
      </div>
      <div className="p-3">{children}</div>
    </section>
  )
}

/** The folder and what its check said; a clear warning when there is none or nobody checked it. */
function FolderSummary({ folder }: { folder: ProjectFolder }) {
  const { t } = useTranslation()
  const path = folder.projectPath.trim()
  if (path && folder.inspecting) return <p role="status" className="text-xs text-fg-muted">{t('projectFolder.checking')}</p>
  if (path && folder.inspected) return <ProjectCard project={folder.inspected} />
  const warning = !path
    ? t('companyNew.folderNone')
    : folder.inspectError
      ? t('companyNew.folderUnchecked', { reason: folder.inspectError.message })
      : t('companyNew.folderUncheckedPlain')
  return (
    <div className="space-y-1.5">
      {path && <p className="break-all font-mono text-xs text-fg">{path}</p>}
      <p role="note" className="flex items-start gap-1.5 rounded-md border border-warning/40 bg-warning-subtle p-2.5 text-sm text-fg">
        <TriangleAlert size={14} aria-hidden="true" className="mt-0.5 flex-shrink-0 text-warning" />
        <span className="min-w-0 break-words">{warning}</span>
      </p>
    </div>
  )
}

/** Step 4: everything chosen, with a way back to each step, and the button that creates the company. */
export function ReviewStep({
  folder, companyName, scopeSize, autonomyLevel, startNow, setStartNow, gitChoice,
  setGitChoice, remoteChoice, setRemoteChoice, agents, availableModels, mutationError, loading,
  slow, unsettled,
  handleSubmit, setStep,
}: {
  folder: ProjectFolder
  companyName: string
  scopeSize: 'S' | 'M' | 'L'
  autonomyLevel: number
  startNow: boolean
  setStartNow: (value: boolean) => void
  gitChoice: GitWorkflowChoice | null
  setGitChoice: (choice: GitWorkflowChoice) => void
  remoteChoice: RemoteChoice | null
  setRemoteChoice: (choice: RemoteChoice) => void
  agents: Agent[]
  availableModels: ModelInfo[]
  mutationError: string | null
  loading: boolean
  /** It has run for a while: say the work goes on. */
  slow: boolean
  /** The creation got no answer: it may have been done. */
  /** The creation got no answer, or its first attempt still runs. */
  unsettled: 'unknown' | 'running' | null
  handleSubmit: () => void
  setStep: (step: number) => void
}) {
  const { t } = useTranslation()
  const { inspected } = folder
  const autonomyLevels = localizedAutonomy(t)
  const roles = localizedRoles(t)
  const selectedAutonomy = autonomyLevels.find(l => l.value === autonomyLevel)!
  const AutonomyIcon = AUTONOMY_ICONS[autonomyLevel]
  const totalBudget = agents.reduce((s, a) => s + (a.token_budget ?? 500000), 0)
  return (
    <div className="space-y-5">
      <div>
        <h2 className="mb-1 text-md font-semibold text-fg">{t('companyNew.reviewTitle')}</h2>
        <p className="text-sm text-fg-muted">{t('companyNew.reviewDescription')}</p>
      </div>

      <div className="space-y-3">
        <Summary title={t('projectFolder.label')} onEdit={() => setStep(0)} editLabel={t('companyNew.edit')}>
          <FolderSummary folder={folder} />
        </Summary>

        <Summary title={t('companyNew.steps.Company')} onEdit={() => setStep(1)} editLabel={t('companyNew.edit')}>
          <p className="text-sm font-semibold text-fg">{companyName}</p>
          <div className="text-meta mt-2 flex flex-wrap gap-3">
            <span className="inline-flex items-center gap-1"><RefreshCw size={11} aria-hidden="true" />{t('companyNew.scopeSummary', { scope: scopeSize })}</span>
          </div>
        </Summary>

        <Summary title={t('companyNew.steps.Autonomy')} onEdit={() => setStep(2)} editLabel={t('companyNew.edit')}>
          <div className="flex flex-wrap items-center gap-2">
            {AutonomyIcon && <AutonomyIcon size={15} aria-hidden="true" className="text-fg" />}
            <span className="text-sm font-medium text-fg">{selectedAutonomy.label}</span>
            <span className={`rounded-md px-1.5 text-xs font-medium leading-5 ${selectedAutonomy.badge}`}>{t('companyNew.level', { level: autonomyLevel })}</span>
          </div>
          <StartChoice checked={startNow} humanLed={autonomyLevel === 1} noFolder={!folder.projectPath.trim()} onChange={setStartNow} />
          <GitSetupChoice inspection={inspected} choice={gitChoice} onChange={setGitChoice} />
          <RemoteSyncChoice inspection={inspected} base={gitChoiceFor(inspected, gitChoice).git_base_branch}
            choice={remoteChoice} onChange={setRemoteChoice} />
        </Summary>

        <Summary title={t('companyNew.teamSummary', { count: agents.length })} onEdit={() => setStep(3)} editLabel={t('companyNew.edit')}>
          <ul className="space-y-1.5">
            {agents.map((a, i) => {
              const roleInfo = roles.find(r => r.value === a.role)
              return (
                <li key={i} className="flex flex-wrap items-center gap-2 text-xs">
                  <Bot size={13} aria-hidden="true" className="flex-shrink-0 text-fg-muted" />
                  <span className="text-sm font-medium text-fg">
                    {a.name ? `${a.name} — ${roleInfo?.label ?? a.role}` : (roleInfo?.label ?? a.role)}
                  </span>
                  <span className={SENIORITIES.find(s => s.value === a.seniority)?.color ?? 'text-fg-muted'}>{t(`companyNew.seniorities.${a.seniority}.label`, { defaultValue: a.seniority })}</span>
                  {a.model && (() => {
                    const mi = availableModels.find(m => m.id === a.model)
                    const tm = TIER_META[mi?.tier ?? DEFAULT_TIER]
                    return (
                      <span className={`rounded-md px-1.5 font-mono text-xs leading-5 ${tm.color}`}>
                        {tm.icon} {a.model}
                      </span>
                    )
                  })()}
                  {a.specialty && <span className="truncate text-fg-muted">· {a.specialty}</span>}
                </li>
              )
            })}
          </ul>
          <p className="mt-2 text-xs text-fg-muted">
            {t('companyNew.totalBudget')} <span className="font-mono tabular-nums text-accent">{t('companyNew.millionTokensMonthly', { amount: (totalBudget / 1000000).toFixed(1) })}</span>
          </p>
        </Summary>
      </div>

      {mutationError && !unsettled && (
        <div role="alert" className="alert-error text-base">{t('companyNew.initializationError', { message: mutationError })}</div>
      )}
      {unsettled && (
        <div role="alert" className="alert-error flex-col items-start text-base">
          <span>{unsettled === 'running' ? t('apiErrors.stillRunning') : t('companyNew.outcomeUnknown')}</span>
          {/* The list is the profile's: read again, so a company created meanwhile is in it. */}
          <Link to="/companies/select" onClick={() => { useAuthStore.getState().loadMe().catch(() => {}) }} className="mt-1 underline">{t('companyNew.checkCompanies')}</Link>
        </div>
      )}
      {/* There, and empty, from the start of the request, so a screen reader hears it fill. */}
      {loading && <p role="status" className="text-xs text-fg-muted">{slow ? t('companyNew.stillWorking') : null}</p>}

      <button type="button" onClick={handleSubmit}
        disabled={loading}
        className="btn-primary w-full">
        {loading ? <Spinner size={13} /> : <Factory size={15} aria-hidden="true" />}
        {loading ? t('companyNew.submitting') : t('companyNew.submit')}
      </button>
    </div>
  )
}
