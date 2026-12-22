/**
 * How far the sprint is, each number once: the tasks done of the total, a bar,
 * a legend with the statuses that still hold tasks, and the backend's health
 * score with its reading in words. How the score is made is one click away.
 */
import { useTranslation } from 'react-i18next'
import { BarChart3 } from 'lucide-react'
import { readHealth } from '../lib/sprintHealth'
import { EmptyState, Panel } from './ui'

const HEALTH_TEXT = { warn: 'text-warning', accent: 'text-success', neutral: 'text-fg-muted' } as const

/** The board's columns after `done`, in the order of the bar. */
const OPEN_STATUSES = [
  { status: 'in_review', fill: 'bg-info' },
  { status: 'in_progress', fill: 'bg-accent-emphasis' },
  { status: 'blocked', fill: 'bg-danger' },
  { status: 'todo', fill: 'bg-neutral-emphasis' },
  { status: 'discarded', fill: 'bg-border-strong' },
] as const

type OpenStatus = typeof OPEN_STATUSES[number]['status']
export type TaskCounts = { total: number; done: number } & Partial<Record<OpenStatus, number>>

export function SprintHealthChart({ counts, healthScore }: { counts: TaskCounts; healthScore: number | null }) {
  const { t } = useTranslation()
  const { total, done } = counts
  const open = OPEN_STATUSES.map(look => ({ ...look, count: counts[look.status] ?? 0 })).filter(({ count }) => count > 0)

  if (total === 0) {
    return (
      <Panel>
        <EmptyState icon={BarChart3} title={t('dashboard.noData', { defaultValue: 'No sprint data available' })} />
      </Panel>
    )
  }

  // The colour follows what the board shows, never the number alone: a
  // blocked task keeps the score amber however high it is.
  const reading = readHealth({ total, done, blocked: counts.blocked ?? 0 })
  return (
    <Panel headingLevel={3} title={t('dashboard.progress')}>
      <div className="space-y-3 p-3">
        <p className="text-md font-semibold tabular-nums text-fg">
          {t('dashboard.tasksDone', { defaultValue: '{{done}} of {{total}} tasks done', done, total })}
        </p>
        <div className="flex h-2 overflow-hidden rounded-full bg-surface-700" aria-hidden="true">
          {[{ fill: 'bg-success', count: done }, ...open].map(({ fill, count }) => (
            <div key={fill} className={fill} style={{ width: `${(count / total) * 100}%` }} />
          ))}
        </div>
        {open.length > 0 && (
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums text-fg">
            {open.map(({ status, fill, count }) => (
              <li key={status} className="flex items-center gap-1.5">
                <span aria-hidden="true" className={`h-2 w-2 rounded-full ${fill}`} />
                {t(`dashboard.count.${status}`, { count })}
              </li>
            ))}
          </ul>
        )}
        {healthScore !== null && (
          <details className="border-t border-border pt-3 text-xs text-fg-muted">
            <summary className="cursor-pointer">
              <span className="tabular-nums text-fg">{t('dashboard.health.score', { score: healthScore })}</span>
              {' · '}
              <span className={`font-medium ${HEALTH_TEXT[reading.tone]}`}>{t(`dashboard.health.${reading.state}`)}</span>
            </summary>
            <p className="mt-1">{t('dashboard.health.rule')}</p>
          </details>
        )}
      </div>
    </Panel>
  )
}
