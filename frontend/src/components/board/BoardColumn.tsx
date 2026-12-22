import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useDroppable } from '@dnd-kit/core'
import { SortableContext, rectSortingStrategy, verticalListSortingStrategy } from '@dnd-kit/sortable'
import {
  AlertTriangle, ArrowRight, CheckCircle2, ChevronsLeft, ChevronsRight, Circle, GitPullRequest, Inbox, UserRoundCheck, XCircle,
} from 'lucide-react'
import type { AgentRunListItem, BacklogItem } from '../../services/api'
import { needsPerson, type BoardStatus } from '../../lib/kanban'
import type { BoardDensity } from '../../hooks/useBoardPreferences'
import { CollapsedCard } from './CollapsedCard'
import { TaskCard } from './TaskCard'
import { CountPill } from '../ui/CountPill'

/** Each status's icon and tone: the column's name always says it in words too. */
const COLUMN_LOOK: Record<BoardStatus, { Icon: typeof Circle; tone: string }> = {
  todo: { Icon: Circle, tone: 'text-fg-muted' },
  in_progress: { Icon: ArrowRight, tone: 'text-info' },
  in_review: { Icon: GitPullRequest, tone: 'text-warning' },
  done: { Icon: CheckCircle2, tone: 'text-status-success' },
  blocked: { Icon: AlertTriangle, tone: 'text-status-error' },
  discarded: { Icon: XCircle, tone: 'text-fg-subtle' },
}

export interface BoardColumnProps {
  id: BoardStatus
  /** A custom column's lane key (`column-<id>`), its drop target and fold key; the status's own column has none. */
  laneKey?: string
  /** For a custom column: the status it is a view of, in words. */
  statusTitle?: string
  title: string
  items: BacklogItem[]
  /** The column's cards before the board's filters. */
  total: number
  filtered: boolean
  sprintId: number
  density: BoardDensity
  collapsed: boolean
  onToggleCollapse: (key: string) => void
  onStatusChange: (id: number, status: BoardStatus, announce?: boolean) => void
  updatingId: number | null
  activeItemId: number | null
  evidenceRuns: Map<number, AgentRunListItem>
  cardActions: (item: BacklogItem) => ReactNode
  keyboardHintId: string
}

/** The column's count: `shown/total` while the board's filters hide some of its cards. */
function ColumnCount({ shown, total, filtered }: { shown: number; total: number; filtered: boolean }) {
  const { t } = useTranslation()
  const partial = filtered && shown !== total
  const label = partial
    ? t('kanbanBoard.column.countFiltered', { shown, count: total })
    : t('kanbanBoard.column.count', { count: total })
  return <CountPill count={partial ? shown : total} total={partial ? total : undefined} label={label} />
}

export function BoardColumn(props: BoardColumnProps) {
  const { t } = useTranslation()
  const { id, title, items, total, filtered, sprintId, collapsed, onToggleCollapse, activeItemId } = props
  const key = props.laneKey ?? id
  const { setNodeRef, isOver } = useDroppable({ id: key })
  const { Icon, tone } = COLUMN_LOOK[id]
  const headingId = `board-column-${key}`
  const fullTitle = props.statusTitle ? t('boardColumns.viewOf', { column: title, status: props.statusTitle }) : title
  const attention = items.filter(needsPerson).length
  const attentionLabel = t('kanbanBoard.column.needsPerson', { count: attention })
  const dropRing = isOver ? 'ring-2 ring-focus ring-offset-0' : ''

  // A column with no card to show is a strip until it is opened: it stays a
  // drop target as tall as the board, and its button stays in the tab order.
  const [opened, setOpened] = useState(false)
  const empty = items.length === 0
  const strip = collapsed || (empty && !opened)
  const toggle = () => {
    if (empty) setOpened(strip)
    if (collapsed || !empty) onToggleCollapse(key)
  }

  if (strip) {
    const dropping = empty && activeItemId !== null
    return (
      <section aria-labelledby={headingId}
        className={`flex w-9 flex-shrink-0 snap-start sm:w-11 flex-col items-center gap-2.5 panel py-2 transition-shadow motion-reduce:transition-none ${dropRing} ${dropping ? 'border-dashed border-accent' : ''}`}>
        <button type="button" data-column-toggle={key} onClick={toggle} aria-expanded={false}
          aria-label={t('kanbanBoard.column.expand', { column: title })} title={t('kanbanBoard.column.expand', { column: title })}
          className="btn-ghost h-7 w-7 rounded-md p-0">
          <ChevronsRight size={14} aria-hidden="true" />
        </button>
        <Icon size={13} className={tone} aria-hidden="true" />
        <h3 id={headingId} className="select-none text-sm font-semibold text-fg [writing-mode:vertical-rl]">{title}</h3>
        <ColumnCount shown={items.length} total={total} filtered={filtered} />
        {attention > 0 && (
          <span role="img" aria-label={attentionLabel} title={attentionLabel}
            className="inline-flex items-center gap-0.5 text-xs font-semibold text-warning">
            <UserRoundCheck size={10} aria-hidden="true" />{attention}
          </span>
        )}
        <SortableContext items={items.map(i => i.id)} strategy={verticalListSortingStrategy}>
          <div ref={setNodeRef} className="flex min-h-[3rem] w-full flex-1 flex-col items-center gap-1.5 px-0.5 pb-1">
            {items.map(item => <CollapsedCard key={item.id} item={item} sprintId={sprintId} />)}
          </div>
        </SortableContext>
      </section>
    )
  }

  return (
    <section aria-labelledby={headingId} data-column-open={empty ? undefined : ''}
      className={`flex w-[85vw] max-w-[20rem] flex-shrink-0 snap-start flex-col panel transition-shadow motion-reduce:transition-none sm:w-72 lg:w-auto lg:min-w-[15rem] lg:max-w-none lg:flex-1 ${dropRing}`}>
      <header className="sticky top-0 z-10 flex h-11 items-center gap-1 rounded-t-xl border-b border-surface-700 bg-surface-900/95 pl-1 pr-2 backdrop-blur-sm">
        <button type="button" data-column-toggle={key} onClick={toggle} aria-expanded={true}
          aria-label={t('kanbanBoard.column.collapse', { column: title })} title={t('kanbanBoard.column.collapse', { column: title })}
          className="btn-ghost h-7 w-6 flex-shrink-0 rounded-md p-0">
          <ChevronsLeft size={14} aria-hidden="true" />
        </button>
        <Icon size={13} className={`flex-shrink-0 ${tone}`} aria-hidden="true" />
        <h3 id={headingId} title={fullTitle} className="min-w-0 truncate text-sm font-semibold text-fg">{title}</h3>
        <ColumnCount shown={items.length} total={total} filtered={filtered} />
        {attention > 0 && (
          <span role="img" aria-label={attentionLabel} title={attentionLabel}
            className="ml-auto inline-flex flex-shrink-0 items-center gap-1 rounded-md bg-warning-subtle px-1.5 text-xs font-semibold leading-5 text-warning ring-1 ring-inset ring-warning/40">
            <UserRoundCheck size={11} aria-hidden="true" />{attention}
          </span>
        )}
      </header>

      <SortableContext items={items.map(i => i.id)} strategy={rectSortingStrategy}>
        {/* A wide column sets its cards side by side, in reading order. */}
        <div ref={setNodeRef} className="grid min-h-[7rem] flex-1 grid-cols-[repeat(auto-fill,minmax(min(100%,22rem),1fr))] content-start gap-2 p-2">
          {items.length === 0 ? (
            <div className={`flex flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed px-3 py-6 text-center text-xs transition-colors motion-reduce:transition-none ${
              isOver ? 'border-accent bg-accent-subtle text-accent' : 'border-surface-700 text-fg-subtle'}`}>
              <Inbox size={16} aria-hidden="true" />
              <span>{filtered ? t('kanbanBoard.column.emptyFiltered') : t('kanban.empty')}</span>
              {activeItemId !== null && <span className="text-xs text-fg-muted">{t('kanbanBoard.column.dropHere')}</span>}
            </div>
          ) : (
            items.map(item => (
              <TaskCard
                key={item.id}
                item={item}
                sprintId={sprintId}
                density={props.density}
                onStatusChange={props.onStatusChange}
                updating={props.updatingId === item.id}
                isDragging={activeItemId === item.id}
                evidenceRun={props.evidenceRuns.get(item.id)}
                actions={props.cardActions(item)}
                keyboardHintId={props.keyboardHintId}
              />
            ))
          )}
        </div>
      </SortableContext>
    </section>
  )
}
