import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ChevronRight, CircleCheck, GitMerge } from 'lucide-react'
import type { BacklogItem, SprintBoard } from '../services/api'
import { HoldBadge } from './board/HoldBadge'
import { ServerText } from './ServerText'
import { CountPill, Panel, StatusBadge } from './ui'

/** Where the integration panel is on the Overview (`pages/SprintWorkspace.tsx`). */
export const INTEGRATION_ANCHOR = 'sprint-integration'

/** The tasks only a person moves, as the backend read them from each task's record. */
function waitingTasks(columns: Record<string, BacklogItem[]>): BacklogItem[] {
  return Object.values(columns).flat().filter(task => task.observed?.waits_for_person)
}

/**
 * What the sprint needs a person for, first on its Overview: the tasks the
 * backend says only a person moves (`observed.waits_for_person`), each with
 * the kind of hold and the recorded reason, and an integration that
 * failed. Nothing waiting is one quiet line.
 */
export function SprintNeedsPerson({ sprint, columns }: { sprint: SprintBoard['sprint']; columns: Record<string, BacklogItem[]> }) {
  const { t } = useTranslation()
  const tasks = waitingTasks(columns)
  const integrationFailed = sprint.integration_state === 'failed'
  const count = tasks.length + (integrationFailed ? 1 : 0)

  if (count === 0) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-fg-muted">
        <CircleCheck size={13} aria-hidden="true" className="shrink-0" />{t('sprintNeeds.nothing')}
      </p>
    )
  }
  return (
    <Panel headingLevel={3} className="border-warning/40" title={t('sprintNeeds.title')}
      count={<CountPill count={count} label={t('sprintNeeds.count', { count })} />}>
      <ul className="data-list">
        {tasks.map(task => (
          <li key={task.id}>
            <Link to={`/sprints/${sprint.id}/tasks/${task.id}`} className="data-row-link flex items-center gap-3">
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="text-sm font-medium text-fg">{task.title}</span>
                  <HoldBadge hold={task.observed?.hold} />
                </span>
                {task.observed?.hold?.reason && (
                  <span className="mt-0.5 line-clamp-2 block text-xs text-fg-muted"><ServerText message={task.observed.hold} stored={task.observed.hold.reason} /></span>
                )}
              </span>
              <ChevronRight size={14} aria-hidden="true" className="shrink-0 text-fg-muted" />
            </Link>
          </li>
        ))}
        {integrationFailed && (
          <li>
            <a href={`#${INTEGRATION_ANCHOR}`} className="data-row-link flex items-center gap-3">
              <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
                <span className="text-sm font-medium text-fg">{t('sprint.integration')}</span>
                <StatusBadge icon={GitMerge} tone="danger" label={t('dashboard.status.integration_failed')} />
              </span>
              <ChevronRight size={14} aria-hidden="true" className="shrink-0 text-fg-muted" />
            </a>
          </li>
        )}
      </ul>
    </Panel>
  )
}
