import React from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { useAnalyticsSummary, useOrchestrationHealth, useSprintBoard } from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { TrendingUp, Zap, CheckSquare, XSquare, Info, RefreshCw, Activity } from 'lucide-react'
import type { OrchestrationHealthWeek } from '../services/api'

function HealthBadge({ score }: { score: number }) {
  const { t } = useTranslation()
  const color = score >= 80 ? 'text-status-success' : score >= 50 ? 'text-warning' : 'text-status-error'
  const bg    = score >= 80 ? 'bg-success-subtle border-success/40' : score >= 50 ? 'bg-warning-subtle border-warning/40' : 'bg-danger-subtle border-danger/40'

  return (
    <div className={`flex items-center gap-2 px-3 py-1.5 rounded-lg border ${bg} group relative`}>
      <span className={`text-lg font-semibold tabular-nums ${color}`}>{score}</span>
      <div>
        <p className="text-xs text-fg-muted leading-none">{t('analytics.healthScore')}</p>
        <p className="text-xs text-fg-muted">/100</p>
      </div>
      {/* Tooltip */}
      <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 w-56 bg-surface-800 border border-surface-700 rounded-lg p-3 text-xs text-fg opacity-0 group-hover:opacity-100 transition-opacity motion-reduce:transition-none pointer-events-none z-10 shadow-card-md">
        {t('analytics.healthExplainer', 'Composite score: task completion rate, blocked items, and sprint velocity')}
      </div>
    </div>
  )
}

// ── Inline SVG bar chart for weekly trend ────────────────────────────────────

function WeeklyTrendChart({ weeks }: { weeks: OrchestrationHealthWeek[] }) {
  const { t } = useTranslation()
  if (weeks.length === 0) return null

  const maxRate = Math.max(...weeks.map(w => w.qa_needs_work_rate), 0.001)
  const BAR_H = 48
  const BAR_W = 20
  const GAP = 6
  const totalW = weeks.length * (BAR_W + GAP) - GAP
  // Room for a 12px week label ("W18") under a single bar.
  const LABEL_W = 32

  return (
    <div className="overflow-x-auto">
      <svg width={Math.max(totalW, LABEL_W)} height={BAR_H + 24} aria-hidden="true">
        {weeks.map((w, i) => {
          const barHeight = Math.round((w.qa_needs_work_rate / maxRate) * BAR_H)
          const x = i * (BAR_W + GAP)
          const y = BAR_H - barHeight
          // Before batch 1 in chart-1, after it in chart-2 (tokens.css), labelled in the legend.
          const post = Boolean(w.post_batch1)
          return (
            <g key={w.week}>
              <title>{w.week}: {(w.qa_needs_work_rate * 100).toFixed(1)}%</title>
              <rect x={x} y={y} width={BAR_W} height={barHeight} rx={2} data-post-batch={post}
                className={post ? 'fill-chart-2' : 'fill-chart-1'} />
              {/* week label — only first and last (two weeks are too narrow for both), each kept inside the chart */}
              {(i === 0 || (i === weeks.length - 1 && weeks.length > 2)) && (
                <text x={i === 0 ? x : x + BAR_W} y={BAR_H + 16} textAnchor={i === 0 ? 'start' : 'end'} className="fill-fg-muted text-xs">
                  {w.week.slice(5)} {/* "W18" portion */}
                </text>
              )}
            </g>
          )
        })}
      </svg>
      {/* Legend */}
      <div className="flex items-center gap-4 mt-2 text-xs text-fg-muted">
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-3 h-3 rounded-sm bg-chart-1" />
          {t('analytics.orchestration_health.pre_batch1')}
        </span>
        <span className="flex items-center gap-1.5">
          <span className="inline-block w-3 h-3 rounded-sm bg-chart-2" />
          {t('analytics.orchestration_health.post_batch1')}
        </span>
      </div>
    </div>
  )
}

// ── Orchestration Health section ──────────────────────────────────────────────

function OrchestrationHealthSection({ companyId }: { companyId: number }) {
  const { t } = useTranslation()
  const { data, isLoading, isError, refetch } = useOrchestrationHealth(companyId)

  if (isLoading) {
    return (
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {[1, 2, 3].map(i => <div key={i} className="skeleton h-24 rounded-lg" />)}
        </div>
        <div className="skeleton h-32 rounded-lg" />
      </div>
    )
  }

  if (isError) {
    return (
      <div className="alert-error flex items-center gap-2">
        <XSquare size={16} aria-hidden="true" /> {t('analytics.error')}
      </div>
    )
  }

  if (!data) return null

  const { weeks, summary, anchor_date } = data
  const pre = summary.pre_batch1
  const post = summary.post_batch1
  // Turns without a reported count are left out of the average, and said so.
  const unreportedTurns = weeks.reduce((sum, w) => sum + (w.developer_turns_without_tokens ?? 0), 0)

  const kpis = [
    {
      label: t('analytics.orchestration_health.qa_rate'),
      pre: `${(pre.qa_needs_work_rate * 100).toFixed(1)}%`,
      post: `${(post.qa_needs_work_rate * 100).toFixed(1)}%`,
    },
    {
      label: t('analytics.orchestration_health.avg_tokens'),
      pre: Math.round(pre.avg_developer_tokens).toLocaleString(),
      post: Math.round(post.avg_developer_tokens).toLocaleString(),
      note: unreportedTurns > 0
        ? t('analytics.orchestration_health.tokens_unreported', { count: unreportedTurns })
        : undefined,
    },
    {
      label: t('analytics.orchestration_health.consult_freq'),
      pre: null,
      post: null,
      raw: weeks.length > 0
        ? weeks.filter(w => w.post_batch1).reduce((s, w) => s + w.architect_consult_count, 0)
        : '—',
    },
  ]

  return (
    <div className="space-y-4">
      {/* Section header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Activity className="text-info" size={14} aria-hidden="true" />
          <h3 className="text-sm font-semibold text-fg">{t('analytics.orchestration_health.title')}</h3>
          {anchor_date && (
            <span className="text-xs text-fg-muted">
              ({t('analytics.orchestration_health.anchor_date')}: {anchor_date})
            </span>
          )}
        </div>
        <button onClick={() => refetch()} className="btn-tool" title={t('common.refresh', 'Refresh')} aria-label={t('common.refresh', 'Refresh')}>
          <RefreshCw size={13} aria-hidden="true" />
        </button>
      </div>

      {/* KPI tiles */}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        {kpis.map(kpi => (
          <div key={kpi.label} className="panel px-3 py-2.5">
            <p className="text-meta mb-2 font-semibold">{kpi.label}</p>
            {kpi.raw !== undefined ? (
              <p className="text-lg font-semibold tabular-nums text-fg">{kpi.raw}</p>
            ) : (
              <div className="flex gap-4">
                <div>
                  <p className="text-xs text-accent font-semibold mb-0.5">{t('analytics.orchestration_health.pre_batch1')}</p>
                  <p className="text-lg font-black text-fg">{kpi.pre}</p>
                </div>
                <div>
                  <p className="text-xs text-info font-semibold mb-0.5">{t('analytics.orchestration_health.post_batch1')}</p>
                  <p className="text-lg font-black text-fg">{kpi.post}</p>
                </div>
              </div>
            )}
            {'note' in kpi && kpi.note && <p className="mt-2 text-xs text-warning">{kpi.note}</p>}
          </div>
        ))}
      </div>

      {/* Weekly trend chart or empty state */}
      {weeks.length === 0 ? (
        <div className="panel p-6 text-center text-fg-muted text-base">
          {t('analytics.orchestration_health.empty')}
        </div>
      ) : (
        <div className="panel px-3 py-2.5">
          <p className="text-meta mb-2 flex items-center gap-1.5 font-semibold">
            <Info size={12} aria-hidden="true" />
            {t('analytics.orchestration_health.weekly_trend')} — {t('analytics.orchestration_health.qa_rate')}
          </p>
          <WeeklyTrendChart weeks={weeks} />
        </div>
      )}
    </div>
  )
}

export const AnalyticsDashboard: React.FC<{ sprintId: number }> = ({ sprintId }) => {
  const { t } = useTranslation()
  useSprintBoard(sprintId || null)
  const { data, isLoading, isError, refetch } = useAnalyticsSummary(sprintId)
  const companyId = useAppStore(state => state.companyId)

  if (!sprintId) {
    return (
      <div className="empty-state py-16">
        <p className="text-fg-muted mb-4">{t('workspace.noSprint')}</p>
        <Link to="/sprints" className="btn btn-ghost">{t('nav.sprints', { defaultValue: 'Sprints' })}</Link>
      </div>
    )
  }

  if (isLoading) {
    return (
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {[1,2,3].map(i => <div key={i} className="skeleton h-24 rounded-lg" />)}
        </div>
        <div className="skeleton h-32 rounded-lg" />
      </div>
    )
  }

  if (isError || !data) {
    return (
      <div className="alert-error flex items-center gap-2">
        <XSquare size={16} aria-hidden="true" /> {t('analytics.error')}
        <button onClick={() => refetch()} className="btn btn-ghost btn-sm">{t('common.retry')}</button>
      </div>
    )
  }

  const analytics = data

  const done    = analytics.tasks_completed ?? 0
  const failed  = analytics.tasks_failed    ?? 0
  const inProg  = analytics.tasks_in_progress ?? 0

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center gap-3 justify-between">
        <div className="flex items-center gap-2">
          <TrendingUp className="text-accent" size={16} aria-hidden="true" />
          <div>
            <h2 className="text-base font-semibold text-fg">{t('analytics.title')}</h2>
            <p className="text-xs text-fg-muted">{t('analytics.subtitle')}</p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <HealthBadge score={analytics.health_score} />
          <button onClick={() => refetch()} className="btn-tool" title={t('common.refresh','Refresh')} aria-label={t('common.refresh','Refresh')}>
            <RefreshCw size={13} aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Stats */}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <div className="panel px-3 py-2.5">
          <div className="flex items-center gap-2 mb-2">
            <Zap size={14} className="text-accent" aria-hidden="true" />
            <p className="text-meta font-semibold">{t('analytics.tokensConsumed')}</p>
          </div>
          <p className="text-lg font-semibold tabular-nums text-fg">{analytics.tokens_consumed.toLocaleString()}</p>
        </div>

        <div className="panel px-3 py-2.5">
          <div className="flex items-center gap-2 mb-2">
            <CheckSquare size={14} className="text-status-success" aria-hidden="true" />
            <p className="text-meta font-semibold">{t('analytics.tasksCompleted')}</p>
          </div>
          <p className="text-lg font-semibold tabular-nums text-fg">{done}</p>
          {inProg > 0 && <p className="text-xs text-fg-muted mt-1">{inProg} {t('analytics.inProgress')}</p>}
        </div>

        <div className="panel px-3 py-2.5">
          <div className="flex items-center gap-2 mb-2">
            <XSquare size={14} className="text-status-error" aria-hidden="true" />
            <p className="text-meta font-semibold">{t('analytics.tasksFailed')}</p>
          </div>
          <p className="text-lg font-semibold tabular-nums text-fg">{failed}</p>
        </div>
      </div>

      {/* Tokens by agent */}
      {analytics.agent_breakdown && analytics.agent_breakdown.length > 0 && (
        <div className="panel px-3 py-2.5">
          <p className="text-meta mb-2 flex items-center gap-1.5 font-semibold">
            <Info size={12} aria-hidden="true" />
            {t('analytics.tokensByAgent')}
          </p>
          <div className="space-y-2">
            {analytics.agent_breakdown.map(({ role, tokens, percentage }: { role: string; tokens: number; percentage: number }) => (
              <div key={role}>
                <div className="flex justify-between text-xs mb-1">
                  <span className="text-fg-muted">{role}</span>
                  <span className="text-fg-muted">{tokens.toLocaleString()} ({percentage}%)</span>
                </div>
                <div className="h-1.5 bg-surface-700 rounded-full overflow-hidden">
                  <div className="h-full bg-accent-emphasis rounded-full" style={{ width: `${percentage}%` }} />
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Executive summary */}
      {analytics.executive_summary && (
        <div className="panel p-4 border-l-4 border-l-accent">
          <p className="text-meta mb-2 font-semibold">{t('analytics.executiveSummary')}</p>
          <p className="text-fg leading-relaxed italic">"{analytics.executive_summary}"</p>
        </div>
      )}

      {/* Orchestration Health */}
      {companyId && (
        <div className="pt-2 border-t border-surface-700">
          <OrchestrationHealthSection companyId={companyId} />
        </div>
      )}
    </div>
  )
}
