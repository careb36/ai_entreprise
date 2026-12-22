/**
 * Home (`/`): what the company needs a person for, what is running and what
 * finished last, each with the way to it. It reads the Review inbox and the
 * sprint list the backend already serves and decides nothing itself. A company
 * without a sprint sees the steps to its first one instead.
 */
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  BookCheck, ChevronRight, CircleCheck, CirclePlay, ClipboardCheck, Inbox as InboxIcon, KeyRound, MonitorX, PauseOctagon, ShieldAlert,
  Siren, Snowflake, type LucideIcon,
} from 'lucide-react'
import { useInbox, useSprints, useWorkspaceStatus } from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { errorDetail, type Inbox, type InboxBlockedTask, type SprintSummary } from '../services/api'
import { parseUtc } from '../lib/utcTime'
import { shownSprintStatus } from '../lib/sprintStatus'
import { ButtonLink, EmptyState, LoadError, LoadingRows, PageHeader, Panel, SprintStatusBadge } from '../components/ui'
import { FirstSteps } from './home/FirstSteps'
import { sprintPath } from './SprintWorkspace'

/** Blocked tasks and finished sprints named here; Review and Sprints have them all. */
const SHOWN = 5
const FINISHED = new Set(['completed', 'cancelled'])

function AttentionRow({ to, icon: Icon, title, children }: { to: string; icon: LucideIcon; title: string; children?: ReactNode }) {
  return (
    <li>
      <Link to={to} className="data-row-link flex items-start gap-3">
        <Icon size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-warning" />
        <span className="min-w-0 flex-1">
          <span className="block break-words text-sm font-medium text-fg">{title}</span>
          {children && <span className="mt-0.5 line-clamp-2 break-words text-xs text-fg-muted">{children}</span>}
        </span>
        <ChevronRight size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-fg-subtle" />
      </Link>
    </li>
  )
}

function BlockedRow({ task }: { task: InboxBlockedTask }) {
  const { t } = useTranslation()
  const [icon, why] = task.risk_hold ? [ShieldAlert, t('home.blocked.riskHold')] as const
    : task.frozen ? [Snowflake, t('home.blocked.frozen')] as const
      : [PauseOctagon, t('home.blocked.stopped')] as const
  return (
    <AttentionRow to={`/sprints/${task.sprint_id}/tasks/${task.id}`} icon={icon} title={task.title}>
      {why} · {task.sprint_name}
    </AttentionRow>
  )
}

function Attention({ inbox, daemonAbsent }: { inbox: Inbox; daemonAbsent: boolean }) {
  const { t } = useTranslation()
  const more = inbox.blocked_tasks.length - SHOWN
  const emergencies = inbox.emergency_changes?.length ?? 0
  const intake = inbox.intake_pending ?? 0
  if (inbox.total === 0 && !daemonAbsent && !inbox.access_review) {
    return (
      <p className="flex items-center gap-2 px-3 py-4 text-sm text-fg-muted">
        <CircleCheck size={16} aria-hidden="true" className="shrink-0 text-success" />{t('home.attention.none')}
      </p>
    )
  }
  return (
    <ul className="data-list">
      {daemonAbsent && <AttentionRow to="/settings/folder" icon={MonitorX} title={t('home.attention.daemon')}>{t('home.attention.daemonHint')}</AttentionRow>}
      {emergencies > 0 && <AttentionRow to="/governance" icon={Siren} title={t('home.attention.emergencies', { count: emergencies })} />}
      {inbox.blocked_tasks.slice(0, SHOWN).map(task => <BlockedRow key={task.id} task={task} />)}
      {more > 0 && <AttentionRow to="/governance" icon={PauseOctagon} title={t('home.attention.moreBlocked', { count: more })} />}
      {inbox.pending_runs > 0 && <AttentionRow to="/governance" icon={ClipboardCheck} title={t('home.attention.runs', { count: inbox.pending_runs })} />}
      {inbox.proposals.length > 0 && <AttentionRow to="/company/procedures" icon={BookCheck} title={t('home.attention.proposals', { count: inbox.proposals.length })} />}
      {intake > 0 && <AttentionRow to="/governance" icon={InboxIcon} title={t('home.attention.intake', { count: intake })} />}
      {inbox.access_review && <AttentionRow to="/governance" icon={KeyRound} title={t('home.attention.accessReview')} />}
    </ul>
  )
}

function SprintItem({ sprint, waitingUntil }: { sprint: SprintSummary; waitingUntil?: string }) {
  const { t, i18n } = useTranslation()
  const facts = [
    t('sprints.progress', { done: sprint.done, total: sprint.total }),
    sprint.blocked > 0 && t('sprints.blockedCount', { count: sprint.blocked }),
    waitingUntil && t('runWindow.waiting', {
      time: parseUtc(waitingUntil).toLocaleString(i18n.language, { weekday: 'short', hour: '2-digit', minute: '2-digit' }),
    }),
  ].filter(Boolean)
  return (
    <li>
      <Link to={sprintPath(sprint.id)} className="data-row-link">
        <span className="flex items-center justify-between gap-3">
          <span className="min-w-0 truncate text-sm font-medium text-fg">{sprint.sprint_name}</span>
          <SprintStatusBadge status={sprint.status} integrationState={sprint.integration_state} />
        </span>
        <span className="mt-0.5 block text-xs tabular-nums text-fg-muted">{facts.join(' · ')}</span>
      </Link>
    </li>
  )
}

function CompanyHome({ companyId }: { companyId: number }) {
  const { t } = useTranslation()
  const inbox = useInbox(companyId)
  const sprints = useSprints(companyId)
  const workspace = useWorkspaceStatus()
  const all = sprints.data ?? []
  const open = all.filter(sprint => !FINISHED.has(shownSprintStatus(sprint.status, sprint.integration_state)))
  const finished = all.filter(sprint => !open.includes(sprint))
  const planLink = <ButtonLink to="/sprints#plan-sprint" variant={open.length === 0 ? 'primary' : 'secondary'}>{t('sprints.planSprint')}</ButtonLink>
  const isNew = sprints.isSuccess && all.length === 0
  const waiting = new Map((inbox.data?.run_window_waiting ?? []).map(wait => [wait.sprint_id, wait.until]))
  // Only what the server says is absent; "unknown" is not reported as a fault.
  const daemonAbsent = workspace.data?.state === 'absent' && open.length > 0

  return (
    <>
      <PageHeader title={t('nav.home')} actions={isNew || !sprints.isSuccess ? undefined : planLink}
        subtitle={inbox.data ? t('home.lead', { count: inbox.data.total }) : undefined} />
      {isNew && <FirstSteps workspace={workspace.data} />}
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        {/* A new company has nothing to attend to yet: the steps say what to do. */}
        {!(isNew && inbox.data?.total === 0) && (
          <Panel title={t('home.attention.title')}
            actions={<Link to="/governance" className="text-xs text-accent hover:underline">{t('home.attention.all')}</Link>}>
            {inbox.isError
              ? <div className="p-3"><LoadError onRetry={() => void inbox.refetch()}>{t('inbox.loadError', { message: errorDetail(inbox.error) })}</LoadError></div>
              : inbox.data
                ? <Attention inbox={inbox.data} daemonAbsent={daemonAbsent} />
                : <div className="p-3"><LoadingRows /></div>}
          </Panel>
        )}
        {!isNew && (
          <div className="space-y-5">
            {sprints.isError ? (
              <LoadError onRetry={() => void sprints.refetch()}>{t('sprints.loadError')}</LoadError>
            ) : !sprints.data ? <LoadingRows /> : (
              <>
                <Panel title={t('home.running.title')}>
                  {open.length === 0
                    ? <p className="px-3 py-4 text-sm text-fg-muted">{t('home.running.none')}</p>
                    : <ul className="data-list">{open.map(sprint => <SprintItem key={sprint.id} sprint={sprint} waitingUntil={waiting.get(sprint.id)} />)}</ul>}
                </Panel>
                {finished.length > 0 && (
                  <Panel title={t('home.finished.title')}
                    actions={<Link to="/sprints" className="text-xs text-accent hover:underline">{t('home.finished.all')}</Link>}>
                    <ul className="data-list">{finished.slice(0, SHOWN).map(sprint => <SprintItem key={sprint.id} sprint={sprint} />)}</ul>
                  </Panel>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </>
  )
}

export default function Home() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  return (
    <div className="page-container">
      {companyId === null
        ? <>
            <PageHeader title={t('nav.home')} />
            <EmptyState icon={CirclePlay} dashed title={t('evidence.selectCompany')}
              actions={<ButtonLink to="/companies/select">{t('workspace.selectCompany')}</ButtonLink>} />
          </>
        // A company of its own: nothing of the previous one shows while the new one loads.
        : <CompanyHome key={companyId} companyId={companyId} />}
    </div>
  )
}
