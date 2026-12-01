import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { SprintRetro } from '../../store/agentStore'
import { GitBranch, HeartPulse, ListChecks, ShieldAlert, type LucideIcon } from 'lucide-react'
import { taskPath } from './identity'
import { phaseLabel } from './format'
import { HoldBadge } from '../board/HoldBadge'
import { StatusLabel } from '../ui'
import type {
  HealthPanelEntry, QuotaTelemetry, SprintTaskEntry, TaskAutonomyEntry,
} from './types'

/** One block of the live-state column: a heading with its icon, then its content. */
function Section({ icon: Icon, title, subtitle, children }: {
  icon: LucideIcon
  title: ReactNode
  subtitle?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="space-y-2 border-b border-border p-3">
      <div>
        <h3 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
          <Icon size={14} aria-hidden="true" className="shrink-0 text-fg-muted" />
          {title}
        </h3>
        {subtitle && <p className="mt-0.5 text-xs text-fg-muted">{subtitle}</p>}
      </div>
      {children}
    </section>
  )
}

const PRIORITY_TONE: Record<SprintTaskEntry['priority'], string> = {
  low: 'text-fg-subtle',
  medium: 'text-fg-muted',
  high: 'text-warning',
  critical: 'text-danger',
}

export function SprintTaskPanel({ tasks, sprintId }: { tasks: SprintTaskEntry[]; sprintId: string }) {
  const { t } = useTranslation()
  if (tasks.length === 0) return null
  return (
    <Section icon={ListChecks} title={t('glassroom.taskSummaryTitle')} subtitle={t('glassroom.taskSummarySubtitle')}>
      <ul className="divide-y divide-border">
        {tasks.map(task => (
          <li key={task.id} className="py-2 first:pt-0 last:pb-0">
            <Link to={taskPath(sprintId, task.id)}
              className="block break-words text-sm font-medium text-fg hover:text-accent hover:underline">
              {task.title}
            </Link>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs">
              <StatusLabel vocabulary="task" value={task.status} />
              <HoldBadge hold={task.hold} />
              <span className={PRIORITY_TONE[task.priority]}>
                {t('glassroom.taskPriority')}: {t(`glassroom.taskPriorityValue.${task.priority}`)}
              </span>
            </div>
            <p className="mt-1 text-xs text-fg-muted">
              {t('glassroom.taskOwner')}: {task.assignee || t('glassroom.unassigned')}
            </p>
          </li>
        ))}
      </ul>
    </Section>
  )
}

const HEALTH_TONE: Record<HealthPanelEntry['tone'], { text: string; dot: string }> = {
  neutral: { text: 'text-fg', dot: 'bg-neutral-emphasis' },
  good: { text: 'text-success', dot: 'bg-success' },
  warn: { text: 'text-warning', dot: 'bg-warning' },
  danger: { text: 'text-danger', dot: 'bg-danger' },
}

/**
 * The sprint's live figures as one list of rows, a label and its value (the
 * value's words carry the meaning; the colour only repeats them), instead of
 * a tile per figure.
 */
export function HealthPanel({ entries }: { entries: HealthPanelEntry[] }) {
  const { t } = useTranslation()
  if (entries.length === 0) return null
  return (
    <Section icon={HeartPulse} title={t('glassroom.healthTitle')}>
      <dl className="divide-y divide-border">
        {entries.map(entry => {
          const tone = HEALTH_TONE[entry.tone]
          return (
            <div key={entry.label} className="flex items-baseline justify-between gap-3 py-1.5">
              <dt className="min-w-0 text-xs text-fg-muted">{entry.label}</dt>
              <dd className={`flex shrink-0 items-center gap-1.5 text-right text-sm font-medium tabular-nums ${tone.text}`}>
                <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${tone.dot}`} />
                {entry.value}
              </dd>
            </div>
          )
        })}
      </dl>
    </Section>
  )
}

export function QuotaTelemetryPanel({ quota }: { quota?: QuotaTelemetry }) {
  const { t } = useTranslation()
  if (!quota || quota.quota <= 0) return null

  const percent = Math.round(quota.ratio * 100)
  const barTone = percent >= 90 ? 'bg-danger' : percent >= 70 ? 'bg-warning' : 'bg-success'

  return (
    <Section icon={ShieldAlert} title={t('glassroom.quotaTitle')}>
      <div className="flex items-center justify-between text-xs text-fg-muted">
        <span>{t('glassroom.quotaUsed')}</span>
        <span className="tabular-nums text-fg">{quota.used} / {quota.quota}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-surface-raised" role="img" aria-label={t('glassroom.quotaPercent', { percent })}>
        <div className={`h-full ${barTone}`} style={{ width: `${Math.max(4, percent)}%` }} />
      </div>
      <div className="flex items-center justify-between text-xs text-fg-muted">
        <span className="tabular-nums">{percent}%</span>
        <span>{t('glassroom.quotaRemaining')}: <span className="tabular-nums">{quota.remaining}</span></span>
      </div>
    </Section>
  )
}

const STEP_TONE: Record<TaskAutonomyEntry['stepStates'][number]['state'], { text: string; dot: string }> = {
  pending: { text: 'text-fg-muted', dot: 'bg-surface-hover' },
  active: { text: 'text-info', dot: 'bg-info' },
  done: { text: 'text-success', dot: 'bg-success' },
  blocked: { text: 'text-danger', dot: 'bg-danger' },
}

export function TaskAutonomyTree({ tasks }: { tasks: TaskAutonomyEntry[] }) {
  const { t } = useTranslation()
  if (tasks.length === 0) return null
  return (
    <Section icon={GitBranch} title={t('glassroom.autonomyTreeTitle')}>
      <ul className="divide-y divide-border">
        {tasks.map(task => (
          <li key={task.id} className="py-2 first:pt-0 last:pb-0">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <p className="break-words text-sm font-medium text-fg">{task.title}</p>
                <p className="mt-0.5 text-xs text-fg-muted">
                  {phaseLabel(t, task.currentPhase)} · {t('glassroom.reworksCount', { n: task.reworkCount })} · {t('glassroom.qaReviewsCount', { n: task.reviewCount })}
                </p>
              </div>
              <span className="font-mono text-xs text-fg-subtle">#{task.id}</span>
            </div>
            <ol className="mt-1.5 space-y-1">
              {task.stepStates.map(step => {
                const tone = STEP_TONE[step.state]
                return (
                  <li key={step.key} className="flex items-start gap-2">
                    <span aria-hidden="true" className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${tone.dot}`} />
                    <div className="min-w-0 flex-1">
                      <span className={`text-xs font-medium ${tone.text}`}>{step.label}</span>
                      {step.detail && <p className="break-words text-xs text-fg-muted">{step.detail}</p>}
                    </div>
                  </li>
                )
              })}
            </ol>
            {task.blockedReason && <p className="mt-1.5 text-xs text-danger">{task.blockedReason}</p>}
          </li>
        ))}
      </ul>
    </Section>
  )
}

// ── Sprint Retrospective Panel ────────────────────────────────────────────────

export function SprintRetroPanel({ retro }: { retro: SprintRetro | null }) {
  const { t } = useTranslation()
  if (!retro) return null

  const rate = retro.completionRate
  const rateTone = rate >= 80 ? 'text-success' : rate >= 50 ? 'text-warning' : 'text-danger'
  const barColor = rate >= 80 ? 'bg-success' : rate >= 50 ? 'bg-warning' : 'bg-danger'
  const rows: Array<[string, ReactNode, string]> = [
    [t('glassroom.retroDone'), `${retro.doneTasks}/${retro.totalTasks}`, 'text-fg'],
    [t('glassroom.retroBlocked'), retro.blockedTasks, retro.blockedTasks > 0 ? 'text-warning' : 'text-fg'],
    [t('glassroom.retroRework'), retro.reworkCycles, retro.reworkCycles > 3 ? 'text-warning' : 'text-fg'],
    [t('glassroom.retroQA'), retro.qaFailures, retro.qaFailures > 2 ? 'text-danger' : 'text-fg'],
  ]

  return (
    <Section icon={HeartPulse} title={t('glassroom.retroTitle')}>
      <div className="flex items-center justify-between">
        <span className="text-xs text-fg-muted">{t('glassroom.retroCompletion')}</span>
        <span className={`text-sm font-semibold tabular-nums ${rateTone}`}>{rate}%</span>
      </div>
      <div className="h-1 w-full rounded-full bg-surface-raised">
        <div className={`${barColor} h-1 rounded-full`} style={{ width: `${rate}%` }} />
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5">
        {rows.map(([label, value, tone]) => (
          <div key={label} className="contents">
            <dt className="text-xs text-fg-muted">{label}</dt>
            <dd className={`text-right text-xs tabular-nums ${tone}`}>{value}</dd>
          </div>
        ))}
      </dl>
    </Section>
  )
}
