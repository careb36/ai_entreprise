import { useTranslation } from 'react-i18next'
import { CircleCheck, Code2, Database, FolderSearch, Gauge, ListChecks, Puzzle, Search, Server, Sparkles } from 'lucide-react'
import type { DetectedStack } from '../../services/api'
import { EmptyState, Spinner, StatusBadge, type StatusTone } from '../../components/ui'
import { FolderField } from './FolderField'
import type { ProjectFolder } from './useProjectFolder'

const COMPLEXITY_TONE: Record<string, StatusTone> = { High: 'danger', Medium: 'warning', Low: 'success' }

/** Step 0: the project folder, the daemon's view of it, and the stack the scan detected. */
export function ProjectStep({ folder, discoveryResult, discoverPending, handleDiscover, mutationError }: {
  folder: ProjectFolder
  discoveryResult: DetectedStack | null
  discoverPending: boolean
  handleDiscover: () => void
  mutationError: string | null
}) {
  const { t } = useTranslation()
  const { projectPath, folderMissing } = folder
  return (
  <div className="space-y-5">
    <div>
      <h2 className="mb-1 text-md font-semibold text-fg">{t('companyNew.scanTitle')}</h2>
      <p className="text-sm text-fg-muted">
        {t('companyNew.scanDescription')}
      </p>
    </div>

    <FolderField id="project-path" folder={folder} busy={discoverPending} onEnter={handleDiscover}
      unavailableHint={t('projectFolder.manualHint')} />

    <div className="flex justify-end">
      <button type="button" onClick={handleDiscover}
        disabled={discoverPending || !projectPath.trim() || folderMissing}
        className="btn-primary min-w-28 flex-shrink-0">
        {discoverPending ? <Spinner size={13} /> : <Search size={14} aria-hidden="true" />}
        {discoverPending ? t('companyNew.scanning') : t('companyNew.scan')}
      </button>
    </div>

    {mutationError && <div className="alert-error text-base">{t('companyNew.discoveryError', { message: mutationError })}</div>}

    {discoveryResult && (
      <section aria-label={t('companyNew.stackDetected')} className="overflow-hidden rounded-lg border border-surface-700 bg-surface-950/40">
        <div className="flex items-center gap-2 border-b border-surface-700 px-3 py-2">
          <CircleCheck size={15} aria-hidden="true" className="flex-shrink-0 text-success" />
          <span className="text-sm font-semibold text-fg">{t('companyNew.stackDetected')} — <span className="font-mono">{discoveryResult.name}</span></span>
        </div>
        <dl className="grid grid-cols-2 gap-px bg-surface-700 text-xs lg:grid-cols-4">
          {[
            { label: t('companyNew.primaryLanguage'), value: discoveryResult.language, icon: Code2 },
            { label: t('companyNew.frameworks'), value: discoveryResult.frameworks?.join(', ') || '—', icon: Puzzle },
            { label: t('companyNew.databases'), value: discoveryResult.databases?.join(', ') || '—', icon: Database },
            { label: t('companyNew.infrastructure'), value: discoveryResult.infra?.join(', ') || '—', icon: Server },
          ].map(({ label, value, icon: Icon }) => (
            <div key={label} className="bg-surface-900 px-3 py-2">
              <dt className="text-meta flex items-center gap-1"><Icon size={11} aria-hidden="true" />{label}</dt>
              <dd className="mt-0.5 break-words font-medium leading-snug text-fg" title={value}>{value}</dd>
            </div>
          ))}
        </dl>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-surface-700 px-3 py-2 text-xs">
          <span className="text-meta tabular-nums">{t('companyNew.filesScanned', { count: discoveryResult.file_count })}</span>
          <div className="flex flex-wrap items-center gap-1.5">
            {discoveryResult.team_source === 'ai' && (
              <StatusBadge icon={Sparkles} tone="brand" label={t('companyNew.aiSuggestion')} />
            )}
            {discoveryResult.team_source === 'rules' && (
              <StatusBadge icon={ListChecks} label={t('companyNew.rulesSuggestion')} />
            )}
            <StatusBadge icon={Gauge} tone={COMPLEXITY_TONE[discoveryResult.complexity] ?? 'neutral'}
              label={t('companyNew.complexity', { level: t(`companyNew.complexityLevels.${discoveryResult.complexity}`, { defaultValue: discoveryResult.complexity }) })} />
          </div>
        </div>
      </section>
    )}

    {!discoveryResult && (
      <EmptyState icon={FolderSearch} dashed title={t('companyNew.noProject')} description={t('companyNew.manualTeamHint')} />
    )}
  </div>
  )
}
