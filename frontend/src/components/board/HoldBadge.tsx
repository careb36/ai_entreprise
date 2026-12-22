import { useTranslation } from 'react-i18next'
import { Clock, Hourglass, Lock, RefreshCw, ShieldAlert, Snowflake, UserRound } from 'lucide-react'
import { serverTextLine } from '../../lib/serverText'
import type { TaskHold } from '../../services/api'

/*
 * What holds a task back, as its record says (`observed.hold`, backend
 * `services/tasks/task_hold.py`): a person, a dependency, a retry or a review
 * the worker runs on its own, a freeze, a risk hold, or the run window. The
 * word and an icon, never the colour alone.
 */

const LOOK: Record<TaskHold['kind'], { icon: typeof Lock; tone: string }> = {
  person: { icon: UserRound, tone: 'bg-danger-subtle text-danger ring-danger/40' },
  dependency: { icon: Hourglass, tone: 'bg-warning-subtle text-warning ring-warning/40' },
  retry_pending: { icon: RefreshCw, tone: 'bg-info-subtle text-info ring-info/40' },
  review_pending: { icon: RefreshCw, tone: 'bg-info-subtle text-info ring-info/40' },
  frozen: { icon: Snowflake, tone: 'bg-surface-raised text-fg ring-border-strong/60' },
  risk_hold: { icon: ShieldAlert, tone: 'bg-warning-subtle text-warning ring-warning/40' },
  run_window: { icon: Clock, tone: 'bg-accent-subtle text-accent ring-accent/40' },
}

/** The hold's words: "Waits for #30" for a dependency, else its kind. */
export function holdLabel(t: ReturnType<typeof useTranslation>['t'], hold: TaskHold): string {
  if (hold.kind === 'dependency') {
    const ids = (hold.waiting_for ?? []).map(id => `#${id}`).join(', ')
    return ids ? t('taskHold.dependencyOn', { ids }) : t('taskHold.dependency')
  }
  return t(`taskHold.${hold.kind}`)
}

export function HoldBadge({ hold }: { hold?: TaskHold | null }) {
  const { t } = useTranslation()
  if (!hold || !LOOK[hold.kind]) return null
  const { icon: Icon, tone } = LOOK[hold.kind]
  const label = holdLabel(t, hold)
  const hint = t(`taskHold.hint.${hold.kind}`)
  const title = hold.reason ? `${hint} — ${serverTextLine(hold, hold.reason)}` : hint
  return (
    <span data-hold={hold.kind} title={title}
      className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-semibold ring-1 ring-inset ${tone}`}>
      <Icon size={11} aria-hidden="true" />{label}
      <span className="sr-only">{` — ${hint}`}</span>
    </span>
  )
}
