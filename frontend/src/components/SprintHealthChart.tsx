/**
 * SprintHealthChart — visualizes sprint health metrics over time.
 *
 * Displays a simple bar chart showing task completion progress
 * and health score trends.
 */

import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { BarChart3 } from 'lucide-react'
import { readHealth } from '../lib/sprintHealth'
import { EmptyState, Panel } from './ui'

const HEALTH_TEXT = { warn: 'text-warning', accent: 'text-success', neutral: 'text-fg-muted' } as const

interface SprintHealthChartProps {
  total: number
  done: number
  inProgress: number
  blocked: number
  healthScore: number | null
}

export function SprintHealthChart({
  total,
  done,
  inProgress,
  blocked,
  healthScore,
}: SprintHealthChartProps) {
  const { t } = useTranslation()

  const percentages = useMemo(() => {
    if (total === 0) return { done: 0, inProgress: 0, blocked: 0, remaining: 100 }
    return {
      done: Math.round((done / total) * 100),
      inProgress: Math.round((inProgress / total) * 100),
      blocked: Math.round((blocked / total) * 100),
      remaining: Math.round(((total - done - inProgress - blocked) / total) * 100),
    }
  }, [total, done, inProgress, blocked])

  // The colour follows what the board shows, never the number alone: a
  // blocked task keeps the score amber however high it is.
  const reading = readHealth({ total, done, blocked })
  const healthColor = healthScore === null ? 'text-fg-muted' : HEALTH_TEXT[reading.tone]

  if (total === 0) {
    return (
      <Panel>
        <EmptyState icon={BarChart3} title={t('dashboard.noData', { defaultValue: 'No sprint data available' })} />
      </Panel>
    )
  }

  return (
    <Panel headingLevel={3} title={t('dashboard.sprintHealth', { defaultValue: 'Sprint Health' })}
      actions={healthScore !== null && (
        <span className={`text-md font-semibold tabular-nums ${healthColor}`}>
          {healthScore}
        </span>
      )}>
    <div className="space-y-4 p-3">

      {/* Stacked progress bar */}
      <div className="space-y-2">
        <div className="flex h-2.5 overflow-hidden rounded-full bg-surface-700">
          {percentages.done > 0 && (
            <div
              className="bg-success transition-all duration-500 motion-reduce:transition-none"
              style={{ width: `${percentages.done}%` }}
              title={t('dashboard.chartTooltip', {
                defaultValue: '{{label}}: {{percent}}%',
                label: t('dashboard.done', { defaultValue: 'Done' }),
                percent: percentages.done,
              })}
            />
          )}
          {percentages.inProgress > 0 && (
            <div
              className="bg-accent-emphasis transition-all duration-500 motion-reduce:transition-none"
              style={{ width: `${percentages.inProgress}%` }}
              title={t('dashboard.chartTooltip', {
                defaultValue: '{{label}}: {{percent}}%',
                label: t('dashboard.inProgress', { defaultValue: 'In Progress' }),
                percent: percentages.inProgress,
              })}
            />
          )}
          {percentages.blocked > 0 && (
            <div
              className="bg-danger transition-all duration-500 motion-reduce:transition-none"
              style={{ width: `${percentages.blocked}%` }}
              title={t('dashboard.chartTooltip', {
                defaultValue: '{{label}}: {{percent}}%',
                label: t('dashboard.blocked', { defaultValue: 'Blocked' }),
                percent: percentages.blocked,
              })}
            />
          )}
          {percentages.remaining > 0 && (
            <div
              className="bg-surface-600 transition-all duration-500 motion-reduce:transition-none"
              style={{ width: `${percentages.remaining}%` }}
              title={t('dashboard.chartTooltip', {
                defaultValue: '{{label}}: {{percent}}%',
                label: t('dashboard.remaining', { defaultValue: 'Remaining' }),
                percent: percentages.remaining,
              })}
            />
          )}
        </div>

        {/* Legend */}
        <div className="text-meta flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <span className="flex items-center gap-1">
              <span aria-hidden="true" className="w-2 h-2 rounded-full bg-success" />
              <span className="tabular-nums">{t('dashboard.done', { defaultValue: 'Done' })} ({done})</span>
            </span>
            <span className="flex items-center gap-1">
              <span aria-hidden="true" className="w-2 h-2 rounded-full bg-accent-emphasis" />
              <span className="tabular-nums">{t('dashboard.inProgress', { defaultValue: 'In Progress' })} ({inProgress})</span>
            </span>
            <span className="flex items-center gap-1">
              <span aria-hidden="true" className="w-2 h-2 rounded-full bg-danger" />
              <span className="tabular-nums">{t('dashboard.blocked', { defaultValue: 'Blocked' })} ({blocked})</span>
            </span>
          </div>
          <span className="tabular-nums">
            {done}/{total} {t('dashboard.tasks', { defaultValue: 'tasks' })}
          </span>
        </div>
      </div>

      {/* Health score indicator */}
      {healthScore !== null && (
        <div className="space-y-1 border-t border-border pt-3">
          <div className="flex flex-wrap justify-between gap-2 text-xs">
            <span className={`font-medium ${HEALTH_TEXT[reading.tone]}`}>{t(`dashboard.health.${reading.state}`, { count: blocked, total })}</span>
            <span className="tabular-nums text-fg-muted">{t('dashboard.health.score', { score: healthScore })}</span>
          </div>
          {/* The score's inputs, so the number is never read alone. */}
          <p className="text-xs text-fg-muted">{t('dashboard.health.inputs', { blocked, total, done })}</p>
        </div>
      )}
    </div>
    </Panel>
  )
}
