import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { useSortable } from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { GripVertical, Hourglass, MessageSquare } from 'lucide-react'
import type { AgentRunListItem, BacklogItem } from '../../services/api'
import { adjacentStatus, needsPerson, relativeTime, type BoardStatus } from '../../lib/kanban'
import { useRoleLabel } from '../../lib/sprintTeam'
import type { BoardDensity } from '../../hooks/useBoardPreferences'
import { CardMenu } from './CardMenu'
import { ObservedSignals, ReportedSignals } from './CardSignals'
import { HoldBadge } from './HoldBadge'
import { RoleAvatar } from './RoleAvatar'

const PRIORITY_DOT: Record<string, string> = {
  critical: 'bg-priority-critical',
  high: 'bg-priority-high',
  medium: 'bg-priority-medium',
  low: 'bg-priority-low',
}

/** The left edge says what needs attention; the words on the card say it too. */
function accentOf(item: BacklogItem): string {
  const hold = item.observed?.hold?.kind
  // Blocked until another task is done, or until the worker retries it: it waits, it is not stuck.
  if (item.status === 'blocked' && hold === 'dependency') return 'border-l-warning'
  if (item.status === 'blocked' && (hold === 'retry_pending' || hold === 'review_pending')) return 'border-l-info'
  if (item.status === 'blocked') return 'border-l-danger'
  if (item.status === 'discarded') return 'border-l-surface-600'
  if (needsPerson(item)) return 'border-l-warning'
  if (item.status === 'in_review') return 'border-l-warning/60'
  if (item.status === 'done') return 'border-l-success/60'
  return 'border-l-surface-600'
}

export function TaskCard({
  item, sprintId, density, onStatusChange, updating, isDragging = false, evidenceRun, actions, keyboardHintId,
}: {
  item: BacklogItem
  sprintId: number
  density: BoardDensity
  /** `announce`: the move came from the keyboard, so the board says where the card went. */
  onStatusChange: (id: number, status: BoardStatus, announce?: boolean) => void
  updating: boolean
  isDragging?: boolean
  evidenceRun?: AgentRunListItem
  actions?: ReactNode
  keyboardHintId: string
}) {
  const { t, i18n } = useTranslation()
  const roleLabel = useRoleLabel()
  const { attributes, listeners, setNodeRef, transform, transition } = useSortable({ id: item.id })
  const compact = density === 'compact'
  const titleId = `card-title-${item.id}`
  const hold = item.observed?.hold ?? null
  // The hold names the dependencies itself; the bare count is for a backend without it.
  const waitingFor = hold ? 0 : item.waiting_for?.length ?? 0
  const waitingLabel = t('kanban.waitsFor', { count: waitingFor, defaultValue: 'Waits for {{count}} tasks' })
  const comments = item.comments?.length ?? 0
  const updated = relativeTime(item.updated_at, i18n.language)
  const priority = t(`kanbanBoard.priority.${item.priority}`, { defaultValue: item.priority })
  const role = item.assignee ? roleLabel(item.assignee) : null

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (!event.altKey || updating) return
    const step = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0
    if (!step) return
    event.preventDefault()
    const next = adjacentStatus(item.status, step)
    if (next) onStatusChange(item.id, next, true)
  }

  return (
    <article
      ref={setNodeRef}
      aria-labelledby={titleId}
      onKeyDown={onKeyDown}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={`card group relative select-none border-l-[3px] ${accentOf(item)} ${compact ? 'px-2.5 py-2' : 'p-3'}
        transition-[border-color,background-color,opacity] duration-150 hover:border-surface-600 hover:bg-surface-750
        focus-within:border-accent/40 motion-reduce:transition-none ${isDragging ? 'opacity-40' : ''}`}
    >
      {/* The title leads, with the row to itself but for the two controls. */}
      <div className="flex items-start gap-1">
        <Link
          id={titleId}
          to={`/sprints/${sprintId}/tasks/${item.id}`}
          aria-describedby={keyboardHintId}
          aria-keyshortcuts="Alt+ArrowLeft Alt+ArrowRight"
          className={`min-w-0 flex-1 break-words font-semibold leading-snug text-fg hover:text-accent hover:underline ${compact ? 'text-sm' : 'text-base'}`}
        >
          {item.title}
        </Link>
        <button
          type="button"
          {...attributes} {...listeners}
          className="focus-ring flex h-6 w-6 flex-shrink-0 cursor-grab items-center justify-center rounded text-fg-subtle hover:bg-surface-hover hover:text-fg active:cursor-grabbing"
          aria-label={t('kanban.dragToReorder')}
        >
          <GripVertical size={14} aria-hidden="true" />
        </button>
        <CardMenu taskId={item.id} title={item.title} status={item.status as BoardStatus} disabled={updating}
          // Announced like a keyboard move, so the board says where the card went and gives
          // focus back to it in its new column once the board refreshes.
          onMove={status => onStatusChange(item.id, status, true)} />
      </div>

      <div className={`space-y-1.5 ${compact ? 'mt-1.5' : 'mt-2'}`}>
        <ObservedSignals item={item} evidenceRun={evidenceRun} compact={compact} />
        <ReportedSignals item={item} compact={compact} />
        {(hold || waitingFor > 0 || item.kind === 'acceptance_tests') && (
          <div className="flex flex-wrap items-center gap-1">
            <HoldBadge hold={hold} />
            {waitingFor > 0 && (
              <span className="inline-flex items-center gap-0.5 rounded-md bg-warning-subtle px-1.5 py-0.5 text-xs font-medium text-warning ring-1 ring-inset ring-warning/40"
                role="img" aria-label={waitingLabel} title={waitingLabel}>
                <Hourglass size={10} aria-hidden="true" />{waitingFor}
              </span>
            )}
            {item.kind === 'acceptance_tests' && (
              <span className="rounded-md bg-accent-subtle px-1.5 py-0.5 text-xs font-medium text-accent ring-1 ring-inset ring-accent/40">
                {t('kanban.acceptanceTests')}
              </span>
            )}
          </div>
        )}
      </div>

      {/* Wraps instead of cutting the role ("QA Engineer", "Ingeniero de QA"): the time moves to its own line. */}
      <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted ${compact ? 'mt-1.5' : 'mt-2.5'}`}>
        <span className="flex min-w-0 items-center gap-1.5"
          title={role ? t('kanbanBoard.card.assignee', { role }) : t('kanbanBoard.card.unassigned')}>
          <RoleAvatar role={item.assignee} size="sm" />
          <span className={compact ? 'sr-only' : 'text-xs text-fg'}>
            {role ?? t('kanbanBoard.card.unassigned')}
          </span>
        </span>
        <span className="inline-flex items-center gap-1" title={t('kanbanBoard.card.priorityTitle', { priority })}>
          <span aria-hidden="true" className={`block h-2 w-2 rounded-full ${PRIORITY_DOT[item.priority] ?? 'bg-neutral-emphasis'}`} />
          <span className="sr-only">{t('kanbanBoard.card.priorityTitle', { priority })}</span>
          <span aria-hidden="true">{priority}</span>
        </span>
        <span className="tabular-nums text-fg-subtle">#{item.id}</span>
        <span className="ml-auto flex flex-shrink-0 items-center gap-2 text-fg-subtle">
          {updated && (
            <time dateTime={item.updated_at} title={t('kanbanBoard.card.updated', { time: updated })}>
              <span className="sr-only">{t('kanbanBoard.card.updated', { time: updated })}</span>
              <span aria-hidden="true">{updated}</span>
            </time>
          )}
          {comments > 0 && (
            <span className="inline-flex items-center gap-0.5" title={t('kanbanBoard.card.messages', { count: comments })}>
              <MessageSquare size={11} aria-hidden="true" />
              <span aria-hidden="true">{comments}</span>
              <span className="sr-only">{t('kanbanBoard.card.messages', { count: comments })}</span>
            </span>
          )}
        </span>
      </div>

      {!compact && actions}
    </article>
  )
}

/** The card under the pointer while it is dragged. */
export function CardPreview({ item }: { item: BacklogItem }) {
  const roleLabel = useRoleLabel()
  return (
    <div className="card w-64 rotate-1 border-l-[3px] border-l-accent p-3 shadow-glow motion-reduce:rotate-0">
      <p className="text-base font-medium text-fg">{item.title}</p>
      <div className="mt-2 flex items-center gap-1.5 text-xs text-fg-muted">
        <RoleAvatar role={item.assignee} size="sm" />
        <span className="truncate">{item.assignee && roleLabel(item.assignee)}</span>
      </div>
    </div>
  )
}
