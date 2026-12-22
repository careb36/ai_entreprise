import { useTranslation } from 'react-i18next'
import type { AgentActivity } from '../../services/api'
import { formatCost, formatRelativeTime } from './display'

export function ActivityRow({
  activity,
  className = '',
}: {
  activity: AgentActivity | undefined
  className?: string
}) {
  const { t } = useTranslation()
  if (!activity || activity.total_tasks === 0) {
    return (
      <p className={`text-xs text-fg-muted ${className}`}>{t('agentsConfig.noActivity')}</p>
    )
  }
  return (
    <div className={`flex flex-wrap items-center gap-x-1.5 text-xs text-fg-muted ${className}`}>
      <span className="tabular-nums text-fg">
        {t('agentsConfig.workedOn', { count: activity.total_tasks })}
      </span>
      {/* The activity record keeps tokens, not money: a cost of 0 means "not tracked", never "free". */}
      {activity.total_cost_usd ? (
        <>
          <span aria-hidden="true">·</span>
          <span className="tabular-nums text-fg">{formatCost(activity.total_cost_usd)}</span>
        </>
      ) : null}
      {activity.last_run_at && (
        <>
          <span aria-hidden="true">·</span>
          <span>{t('agentsConfig.lastWorked', { time: formatRelativeTime(activity.last_run_at, t) })}</span>
        </>
      )}
      {activity.last_model && (
        <>
          <span aria-hidden="true">·</span>
          <span className="font-mono text-fg-muted">{activity.last_model}</span>
        </>
      )}
    </div>
  )
}
