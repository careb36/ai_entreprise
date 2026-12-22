/**
 * Sprints — every sprint of the selected company, the running ones first, then
 * those that wait for something, plus the planner to launch the next one. A
 * row says what a person chooses a sprint by; its tokens, prompt weight and
 * rework requests are on the sprint's Overview.
 */
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Building2, CircleAlert, Layers, LineChart, Plus, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { useAppStore } from '../store/useAppStore'
import { useCurrentRole, useSprints } from '../hooks/useQueries'
import { useBenchScorecards } from '../hooks/useBench'
import { formatCostCents } from '../services/cost'
import { useSprintsWithArchived, type ManagedSprint } from '../services/sprintAdmin'
import { SprintAdminActions } from '../components/SprintAdminActions'
import { QuickLaunch } from '../components/QuickLaunch'
import { sprintPath } from './SprintWorkspace'
import { formatCalendarDate } from '../lib/calendarDate'
import { attentionFirst } from '../lib/sprintOrder'
import { LearningTrend } from '../components/LearningTrend'
import { ManagerRecordCard } from '../components/ManagerRecordCard'
import { RoutingRecord } from '../components/RoutingRecord'
import { GateRefutations } from '../components/GateRefutations'
import { MissingModuleMentions } from '../components/MissingModuleMentions'
import { ConflictMetrics } from '../components/ConflictMetrics'
import { buttonClasses, Checkbox, CountPill, Disclosure, EmptyState, PageHeader, Panel, SprintStatusBadge } from '../components/ui'

function SprintRow({ sprint, current, companyId, role }: { sprint: ManagedSprint; current: boolean; companyId: number; role: string | null }) {
  const { t, i18n } = useTranslation()
  const pct = sprint.total > 0 ? Math.round((sprint.done / sprint.total) * 100) : 0
  // Only a cost the backend priced; an unknown price is on the sprint's Overview, with its reason.
  const cost = sprint.cost ? formatCostCents(sprint.cost.cost_cents, i18n.language) : null
  return (
    <li className="data-row grid grid-cols-[minmax(0,1fr)_1.75rem] items-center gap-x-4 gap-y-1.5 lg:grid-cols-[minmax(0,1fr)_15rem_4rem_7rem_1.75rem]">
      <div className="min-w-0">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <Link to={sprintPath(sprint.id)} className="min-w-0 truncate rounded-sm text-sm font-semibold text-fg hover:text-accent">
            {sprint.sprint_name}
          </Link>
          <SprintStatusBadge status={sprint.status} integrationState={sprint.integration_state} />
          {current && <span className="text-meta">{t('sprints.lastOpened', { defaultValue: 'Last opened' })}</span>}
          {sprint.archived_at && (
            <span className="text-meta">
              {t('sprintAdmin.archivedBy', { defaultValue: 'Archived by {{who}}', who: sprint.archived_by ?? '—' })}
            </span>
          )}
        </div>
        {sprint.goal && <p className="mt-0.5 truncate text-xs text-fg-muted" title={sprint.goal}>{sprint.goal}</p>}
      </div>
      {/* One line under the name on a phone; from lg each fact is its own column. */}
      <div className="col-start-1 flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1 text-xs tabular-nums text-fg-muted lg:contents">
        <div className="flex min-w-0 items-center gap-2">
          <div className="h-1.5 w-16 shrink-0 overflow-hidden rounded-full bg-surface-700" aria-hidden="true">
            <div className="h-full rounded-full bg-accent-emphasis" style={{ width: `${pct}%` }} />
          </div>
          <span className="whitespace-nowrap">{t('sprints.progress', { defaultValue: '{{done}} / {{total}} done', done: sprint.done, total: sprint.total })}</span>
          {sprint.blocked > 0 && (
            <span className="inline-flex items-center gap-1 whitespace-nowrap font-medium text-warning">
              <CircleAlert size={12} aria-hidden="true" />
              {t('sprints.blockedCount', { count: sprint.blocked, defaultValue: '{{count}} blocked' })}
            </span>
          )}
        </div>
        <span className="lg:text-right [&:empty]:hidden lg:[&:empty]:block">{cost}</span>
        <span className="whitespace-nowrap lg:text-right">
          {sprint.start_date
            ? <time dateTime={sprint.start_date}>{formatCalendarDate(sprint.start_date, i18n.language)}</time>
            : t('sprints.noStartDate', { defaultValue: 'Not started' })}
        </span>
      </div>
      <SprintAdminActions sprint={sprint} companyId={companyId} role={role} />
    </li>
  )
}

export default function Sprints() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const activeSprintId = useAppStore(state => state.activeSprintId)
  const setActiveSprint = useAppStore(state => state.setActiveSprint)
  const role = useCurrentRole()
  const [showArchived, setShowArchived] = useState(false)
  const listed = useSprints(companyId)
  const withArchived = useSprintsWithArchived(companyId, showArchived)
  const shown = showArchived ? withArchived : listed
  const { isLoading, isError, refetch } = shown
  const sprints = attentionFirst<ManagedSprint>(shown.data ?? [])
  // The learning trend reads the company's listed sprints, never the archived ones.
  const trend = listed.data ?? []
  const bench = useBenchScorecards()

  return (
    <div className="page-container space-y-6">
      <PageHeader
        title={t('nav.sprints', { defaultValue: 'Sprints' })}
        subtitle={t('sprints.subtitle', { defaultValue: 'Every sprint of this company, active and blocked ones first.' })}
        actions={companyId !== null && (
          <>
            <Checkbox className="items-center" checked={showArchived} onChange={e => setShowArchived(e.target.checked)}
              label={t('sprintAdmin.showArchived', { defaultValue: 'Show archived sprints' })} />
            {/* The page's one primary action, in its header (Vercel); with no sprint yet the empty state carries it. */}
            {sprints.length > 0 && (
              <a href="#plan-sprint" className={buttonClasses({ variant: 'primary' })}>
                <Plus size={14} aria-hidden="true" />{t('sprints.planSprint', { defaultValue: 'Plan a sprint' })}
              </a>
            )}
          </>
        )}
      />

      {companyId === null ? (
        <EmptyState icon={Building2} dashed
          title={t('sprints.selectCompany', { defaultValue: 'Select a company to see its sprints.' })}
          actions={<Link to="/companies/select" className="btn-tool border border-surface-700">{t('workspace.selectCompany', { defaultValue: 'Select company' })}</Link>} />
      ) : isLoading ? (
        <div role="status" aria-label={t('common.loading', { defaultValue: 'Loading...' })} className="space-y-2">
          {[0, 1, 2].map(index => <div key={index} className="skeleton h-12 rounded-xl" />)}
        </div>
      ) : isError ? (
        <div role="alert" className="alert-error items-center">
          {t('sprints.loadError', { defaultValue: 'Failed to load sprints.' })}
          <button type="button" className="btn-tool ml-auto" onClick={() => refetch()}>
            <RefreshCw size={13} aria-hidden="true" />{t('common.retry', { defaultValue: 'Retry' })}
          </button>
        </div>
      ) : sprints.length === 0 ? (
        <EmptyState icon={Layers} dashed
          title={t('sprints.emptyTitle', { defaultValue: 'No sprints yet' })}
          description={t('sprints.emptyDescription', { defaultValue: 'Plan a sprint below, or create a new company with a foundation sprint.' })}
          actions={<>
            <a href="#plan-sprint" className="btn btn-primary btn-sm">{t('sprints.planSprint', { defaultValue: 'Plan a sprint' })}</a>
            <Link to="/companies/new" className="btn-tool border border-surface-700">{t('nav.newCompany', { defaultValue: 'New company' })}</Link>
          </>} />
      ) : (
        <>
          {/* What people come here for first: the sprints. The analytics follow, closed until wanted. */}
          <Panel title={t('sprints.listTitle')}
            count={<CountPill count={sprints.length} label={t('sprints.count', { count: sprints.length })} />}>
            <ul className="data-list" aria-label={t('nav.sprints', { defaultValue: 'Sprints' })}>
              {sprints.map(sprint => (
                <SprintRow key={sprint.id} sprint={sprint} current={sprint.id === activeSprintId} companyId={companyId} role={role} />
              ))}
            </ul>
          </Panel>
          <Disclosure icon={LineChart} summary={t('sprints.analyticsTitle')} description={t('sprints.analyticsHint')}>
            <div className="space-y-6">
              <LearningTrend sprints={trend} benchCards={bench.data?.cards} />
              <RoutingRecord companyId={companyId} />
              <GateRefutations companyId={companyId} />
              <MissingModuleMentions companyId={companyId} />
              <ConflictMetrics companyId={companyId} />
              <ManagerRecordCard companyId={companyId} />
            </div>
          </Disclosure>
        </>
      )}

      {/* Always here, with its heading: Home links to /sprints#plan-sprint and the shell focuses it. */}
      <section id="plan-sprint" aria-label={t('sprints.planSprint', { defaultValue: 'Plan a sprint' })} className="scroll-mt-20">
        <QuickLaunch headingLevel={2} onSuccess={id => setActiveSprint(id)} />
      </section>
    </div>
  )
}
