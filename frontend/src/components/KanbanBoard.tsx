/**
 * The sprint board: five status columns of task cards, moved by drag and
 * drop, by the keyboard (Alt+←/→ on a card, or dnd-kit's Space and arrows on
 * its handle) or with the status select on the card.
 *
 * The design follows the board of AixleHQ/flow (app/frontend/pages/Projects/
 * Board/, Apache-2.0, Copyright 2026 Dualboot Partners, LLC): columns with a sticky header,
 * a count and a fold into a narrow strip that keeps its tasks as draggable
 * chips, horizontal scrolling, cards with the assignee's avatar and the time
 * of the last change, built-in presets beside the filters, an activity side
 * panel and the "/" shortcut to the search. Re-implemented here in React and
 * TailwindCSS; no code was copied. The parts are in components/board/.
 *
 * A company's custom columns (docs/WORKFLOWS.md §3.5, issue #829 slice 4)
 * are views over the statuses: each status's own column comes first, then
 * its custom columns. A move between two columns of one status only places
 * the card (no status change, no event); a move to another status is the
 * status move above. With no custom column the board is today's.
 *
 * The page around it (SprintTaskViews) may add conditions to the Filters
 * panel and a layout to the View panel, and replace the columns with its own
 * result: the toolbar stays mounted, so a panel being edited stays open.
 */
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { AlertCircle, Loader2, RefreshCw } from 'lucide-react'
import {
  DndContext, DragOverlay, KeyboardSensor, PointerSensor, closestCenter, pointerWithin, rectIntersection,
  useSensor, useSensors, type CollisionDetection, type DragEndEvent, type DragStartEvent,
} from '@dnd-kit/core'
import { BacklogItem, errorDetail } from '../services/api'
import type { BoardMoveResult } from '../services/boardMoves'
import { usePlaceCard } from '../services/boardColumns'
import { useAgentRuns, useCurrentRole, useSprintBoard, useUpdateBacklogItem } from '../hooks/useQueries'
import { useBoardPreferences } from '../hooks/useBoardPreferences'
import { useNavigate } from 'react-router-dom'
import { ObjectiveText, PlannerFallbackNote } from './PlannerFallback'
import { useAppStore } from '../store/useAppStore'
import { TASK_WORKER_PRODUCER, latestRunsByTask } from '../lib/taskEvidence'
import { prefersReducedMotion } from '../lib/motion'
import {
  BOARD_COLUMNS, BOARD_PRESETS, EMPTY_FILTERS, MOVABLE_STATUSES, boardLanes, describeCarry, describeMove, dropAction, filterColumns,
  filtersActive, findLaneKeyByItemId, matchesPreset, rolesOf, type BoardFilters, type BoardPreset, type BoardStatus,
} from '../lib/kanban'
import { MoveToSprint } from './MoveToSprint'
import { ActivityPanel } from './board/ActivityPanel'
import { BoardColumn } from './board/BoardColumn'
import { BoardToolbar } from './board/BoardToolbar'
import { ColumnsEditor } from './board/ColumnsEditor'
import { CardPreview } from './board/TaskCard'
import { useEdgeFades } from './board/useEdgeFades'
import { boardKeyboardCoordinates, keyboardLane } from './board/keyboardDrag'
import { useBoardDndAccessibility } from './board/dndAccessibility'

function BoardSkeleton() {
  return (
    <div className="flex min-w-0 gap-3 overflow-x-auto p-4" aria-hidden="true">
      {BOARD_COLUMNS.filter(c => c.id !== 'discarded').map(c => (
        <div key={c.id} className="panel w-64 flex-shrink-0 space-y-2 p-2">
          <div className="skeleton mb-3 h-5 w-28 rounded" />
          {[1, 2].map(i => <div key={i} className="skeleton h-24 rounded-lg" />)}
        </div>
      ))}
    </div>
  )
}

/** What the page adds to the board's toolbar, and the result it shows in place of the columns. */
export interface BoardExtension {
  filters: ReactNode
  filterCount: number
  onClearFilters: () => void
  layout: ReactNode
  /** Replaces the columns; gets the ids the board's own filters leave, or null when none applies. */
  result?: (matching: ReadonlySet<number> | null) => ReactNode
}

export default function KanbanBoard({ sprintId, extension }: { sprintId: string | null; extension?: BoardExtension }) {
  const { t } = useTranslation()
  const idNum = sprintId ? parseInt(sprintId, 10) : null
  const uid = useId()
  const hintId = `${uid}-keys`
  const activityPanelId = `${uid}-activity`
  const columnsPanelId = `${uid}-columns`

  const { data: board, isLoading, isError, refetch } = useSprintBoard(idNum)
  const updateMutation = useUpdateBacklogItem()
  const placeMutation = usePlaceCard(idNum)
  const companyId = useAppStore(state => state.companyId)
  // One request per board, not one per card: every task-worker run in this sprint.
  const { data: sprintRuns } = useAgentRuns(idNum ? companyId : null, {
    producer: TASK_WORKER_PRODUCER,
    sprint_id: idNum ?? undefined,
    limit: 500,
  })
  const evidenceRuns = useMemo(() => latestRunsByTask(sprintRuns?.agent_runs ?? []), [sprintRuns])

  const [activeItem, setActiveItem] = useState<BacklogItem | null>(null)
  // What the last move did: queued, reopened, or why the task waits.
  const [notice, setNotice] = useState<{ text: string; error?: boolean } | null>(null)
  const [filters, setFilters] = useState<BoardFilters>(EMPTY_FILTERS)
  const [activityOpen, setActivityOpen] = useState(false)
  const [columnsOpen, setColumnsOpen] = useState(false)
  const searchRef = useRef<HTMLInputElement>(null)
  const columnsRef = useRef<HTMLDivElement>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  // The task a keyboard move sent to another column: focus follows it there.
  const [focusTarget, setFocusTarget] = useState<{ id: number; status: BoardStatus } | null>(null)
  const prefs = useBoardPreferences(idNum)
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'
  const navigate = useNavigate()

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    // Space or Enter on a card's handle picks it up, the arrows move it, Space drops it.
    useSensor(KeyboardSensor, { coordinateGetter: boardKeyboardCoordinates }),
  )

  // "/" anywhere on the page but a field puts the cursor in the board's search.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null
      if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return
      if (target && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable)) return
      if (!searchRef.current) return
      event.preventDefault()
      searchRef.current.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  const columns = useMemo(() => board?.columns ?? {}, [board])
  // The lanes the board shows: today's six, or each status's own and its custom columns.
  const { lanes, items: laneItems } = useMemo(() => boardLanes(board ?? { columns: {} }), [board])
  // pointerWithin gives priority to whatever the pointer is directly over (including
  // empty columns). Falls back to rectIntersection then closestCenter for overlapping cases.
  const collisionDetection: CollisionDetection = useCallback((args) => {
    const lane = keyboardLane(args, findLaneKeyByItemId(laneItems, Number(args.active.id)))
    if (lane !== null) return [{ id: lane }]
    const pointer = pointerWithin(args)
    if (pointer.length > 0) return pointer
    const rect = rectIntersection(args)
    if (rect.length > 0) return rect
    return closestCenter(args)
  }, [laneItems])

  const custom = (board?.board_columns ?? []).length > 0
  const laneNames = useMemo(() => (custom
    ? Object.fromEntries(lanes.map(lane => [lane.key, lane.label ?? t(lane.titleKey)]))
    : undefined), [custom, lanes, t])
  const allItems = useMemo(() => Object.values(columns).flat(), [columns])
  const visible = useMemo(() => filterColumns(laneItems, filters), [laneItems, filters])
  const fades = useEdgeFades(columnsRef, [board, visible])
  // On a phone the empty strips would take the first screen: start at the first
  // column with cards. The strips are one swipe back, and the left fade says so.
  const loaded = Boolean(board)
  useEffect(() => {
    const el = columnsRef.current
    const first = el?.querySelector<HTMLElement>('[data-column-open]')
    if (!loaded || !el || !first || el.clientWidth >= 640) return
    el.scrollLeft += first.getBoundingClientRect().left - el.getBoundingClientRect().left - 12
  }, [loaded, idNum])
  const dndAccessibility = useBoardDndAccessibility(laneItems, laneNames)
  const roles = useMemo(() => rolesOf(columns), [columns])
  const presetCounts = useMemo(() => Object.fromEntries(
    BOARD_PRESETS.map(preset => [preset, allItems.filter(item => matchesPreset(item, preset)).length]),
  ) as Record<BoardPreset, number>, [allItems])

  // Once the refreshed board shows the moved task in its new column (the move
  // remounts its card there), focus its title, or its chip in a folded column,
  // or, when a filter now hides it, that column's fold button.
  useEffect(() => {
    if (!focusTarget || !rootRef.current) return
    const current = allItems.find(entry => entry.id === focusTarget.id)
    if (current && current.status !== focusTarget.status) return
    const root = rootRef.current
    const target = root.querySelector<HTMLElement>(`#card-title-${focusTarget.id}`)
      ?? root.querySelector<HTMLElement>(`[data-task-chip="${focusTarget.id}"]`)
      ?? root.querySelector<HTMLElement>(`[data-column-toggle="${focusTarget.status}"]`)
    target?.focus()
    setFocusTarget(null)
  }, [focusTarget, allItems, visible, prefs.collapsed])

  const handleStatusChange = (itemId: number, newStatus: BoardStatus, announce = false, columnId: number | null = null) => {
    setNotice(null)
    if (newStatus === 'discarded') {
      setNotice({ text: t('kanban.discardFromTask'), error: true })
      return
    }
    const item = allItems.find(entry => entry.id === itemId)
    const column = BOARD_COLUMNS.find(c => c.id === newStatus)
    updateMutation.mutate({ itemId, data: { status: newStatus } }, {
      onSuccess: result => {
        const text = describeMove(t, result as BoardMoveResult)
          ?? (announce && item && column ? t('kanbanBoard.card.moved', { title: item.title, column: t(column.titleKey) }) : null)
        setNotice(text ? { text } : null)
        if (announce) setFocusTarget({ id: itemId, status: newStatus })
        // Dropped on a custom column: once the status move holds, place it there.
        if (columnId !== null && (result as BacklogItem).status === newStatus) placeCard(itemId, columnId)
      },
      onError: error => setNotice({ text: errorDetail(error), error: true }),
    })
  }

  const placeCard = (itemId: number, columnId: number | null) => {
    placeMutation.mutate({ taskId: itemId, columnId }, {
      onError: error => setNotice({ text: errorDetail(error), error: true }),
    })
  }

  const cardActions = (item: BacklogItem) => (canManage && idNum && MOVABLE_STATUSES.includes(item.status) ? (
    <MoveToSprint item={item} sprintId={idNum} companyId={companyId}
      onMoved={result => setNotice({ text: describeCarry(t, result) })} />
  ) : null)

  const handleDragStart = (event: DragStartEvent) => {
    setActiveItem(allItems.find(entry => entry.id === event.active.id) ?? null)
  }

  const handleDragEnd = (event: DragEndEvent) => {
    setActiveItem(null)
    const { active, over } = event
    if (!over || active.id === over.id) return
    const overId = String(over.id)
    const laneKey = lanes.some(lane => lane.key === overId) ? overId : findLaneKeyByItemId(laneItems, Number(over.id))
    const lane = lanes.find(entry => entry.key === laneKey)
    if (!lane) return
    const itemId = active.id as number
    const placedIn = board?.placements?.[String(itemId)] ?? null
    const action = dropAction(allItems.find(entry => entry.id === itemId), lane, custom, placedIn)
    if (action?.kind === 'place') placeCard(itemId, action.columnId)  // Within one status: a view change only.
    else if (action?.kind === 'status') handleStatusChange(itemId, action.status, false, action.columnId)
  }

  if (!idNum) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 py-12 text-fg-subtle">
        <AlertCircle size={28} className="text-fg-subtle" aria-hidden="true" />
        <p className="text-base text-fg">{t('kanban.noActiveSprint')}</p>
      </div>
    )
  }

  if (isLoading && !board) return <BoardSkeleton />

  if (isError && !board) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 py-12 text-fg-subtle">
        <AlertCircle size={28} className="text-danger" aria-hidden="true" />
        <p className="text-base text-danger">{t('kanban.error')}</p>
        <button onClick={() => refetch()} className="btn-ghost btn-sm mt-1 flex items-center gap-1.5">
          <RefreshCw size={12} aria-hidden="true" />
          <span>{t('kanban.refresh')}</span>
        </button>
      </div>
    )
  }

  if (!board) {
    return (
      <div className="flex flex-1 items-center justify-center gap-2 py-12 text-fg-subtle">
        <Loader2 className="animate-spin motion-reduce:animate-none" size={20} aria-hidden="true" />
        <span className="text-base">{t('kanban.loading')}</span>
      </div>
    )
  }

  const filtering = filtersActive(filters)
  const shown = Object.values(visible).reduce((sum, items) => sum + items.length, 0)
  const laneKeys = lanes.map(lane => lane.key)
  const allCollapsed = laneKeys.every(id => prefs.collapsed.includes(id))
  const result = extension?.result
  const matching = result && filtering ? new Set(Object.values(visible).flat().map(item => item.id)) : null

  return (
    <div ref={rootRef} className="flex h-full flex-col">
      {/* The page's h1 names the sprint: the columns' h3 only need this level (WCAG 2.2 SC 1.3.1). */}
      <h2 className="sr-only">{t('kanban.title')}</h2>
      <BoardToolbar
        total={board.total}
        shown={shown}
        filters={filters}
        onFiltersChange={setFilters}
        roles={roles}
        presetCounts={presetCounts}
        extraFilters={extension?.filters}
        extraFilterCount={extension?.filterCount}
        onClear={() => { setFilters(EMPTY_FILTERS); extension?.onClearFilters() }}
        layoutControl={extension?.layout}
        columnsShown={!result}
        density={prefs.density}
        onDensityChange={prefs.setDensity}
        allCollapsed={allCollapsed}
        onToggleAll={() => prefs.setAllCollapsed(allCollapsed ? [] : laneKeys)}
        activityOpen={activityOpen}
        onToggleActivity={() => setActivityOpen(open => !open)}
        activityPanelId={activityPanelId}
        onRefresh={() => refetch()}
        refreshing={isLoading}
        searchRef={searchRef}
        columnsOpen={columnsOpen}
        onToggleColumns={canManage ? () => setColumnsOpen(open => !open) : undefined}
        columnsPanelId={columnsPanelId}
      />
      {canManage && columnsOpen && !result && (
        <ColumnsEditor companyId={board.sprint.company_id} panelId={columnsPanelId} onClose={() => setColumnsOpen(false)} />
      )}
      <p id={hintId} className="sr-only">{t('kanbanBoard.keyboardHint')}</p>

      {(board.sprint.planner_fallback || board.sprint.objective) && (
        <div className="mx-4 mt-3 space-y-2">
          {/* Planned without the model: a Manager plans again from the objective, whole. */}
          <PlannerFallbackNote
            fallback={board.sprint.planner_fallback}
            onRetry={canManage ? () => navigate('/sprints#plan-sprint', { state: { objective: board.sprint.objective ?? '' } }) : undefined}
          />
          <ObjectiveText objective={board.sprint.objective} />
        </div>
      )}

      {notice && (
        <p role={notice.error ? 'alert' : 'status'}
          className={`mx-4 mt-3 rounded-lg border px-3 py-2 text-xs ${notice.error ? 'border-danger/40 bg-danger-subtle text-danger' : 'border-accent/40 bg-accent-subtle text-accent'}`}>
          {notice.text}
        </p>
      )}

      <div className="flex min-h-0 flex-1">
        {result ? <div className="min-w-0 flex-1">{result(matching)}</div> : (
        <DndContext
          sensors={sensors}
          collisionDetection={collisionDetection}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
          onDragCancel={() => setActiveItem(null)}
          accessibility={dndAccessibility}
        >
          {/* A column with cards is at least 15rem wide and shares the space
              left; one without is a strip, so the cards get the width. What
              does not fit scrolls, and a fade on the edge says there is more
              (issue #793). The scroll padding keeps a focused card out from
              under its column's sticky header (WCAG 2.2 SC 2.4.11). */}
          <div className="relative min-w-0 flex-1">
          <div
            ref={columnsRef}
            role="region"
            aria-label={t('kanbanBoard.columnsRegion')}
            tabIndex={0}
            className="min-h-[26rem] min-w-0 scroll-px-3 scroll-pt-12 snap-x snap-mandatory overflow-auto overscroll-x-contain focus-visible:outline-offset-[-2px] sm:snap-none lg:max-h-[calc(100dvh-14rem)]"
          >
            <div className="flex min-h-[26rem] min-w-max items-stretch gap-2 p-3 lg:min-w-0">
              {lanes.filter(({ key, status }) => status !== 'discarded' || (laneItems[key] ?? []).length > 0).map(lane => (
                <BoardColumn
                  key={lane.key}
                  id={lane.status}
                  laneKey={lane.columnId === null ? undefined : lane.key}
                  statusTitle={lane.label === undefined ? undefined : t(lane.titleKey)}
                  title={lane.label ?? t(lane.titleKey)}
                  items={visible[lane.key] ?? []}
                  total={(laneItems[lane.key] ?? []).length}
                  filtered={filtering}
                  sprintId={idNum}
                  density={prefs.density}
                  collapsed={prefs.collapsed.includes(lane.key)}
                  onToggleCollapse={prefs.toggleColumn}
                  onStatusChange={handleStatusChange}
                  updatingId={updateMutation.isPending ? updateMutation.variables?.itemId ?? null : null}
                  activeItemId={activeItem?.id ?? null}
                  evidenceRuns={evidenceRuns}
                  cardActions={cardActions}
                  keyboardHintId={hintId}
                />
              ))}
              {shown === 0 && (
                <p className="self-start px-3 py-8 text-sm text-fg-muted">
                  {filtering ? t('kanbanBoard.column.emptyFiltered') : t('kanban.empty')}
                </p>
              )}
            </div>
          </div>
          {fades.left && <div aria-hidden="true" data-edge-fade="left" className="pointer-events-none absolute inset-y-0 left-0 w-8 bg-linear-to-r from-canvas to-transparent" />}
          {fades.right && <div aria-hidden="true" data-edge-fade="right" className="pointer-events-none absolute inset-y-0 right-0 w-10 bg-linear-to-l from-canvas to-transparent" />}
          </div>

          <DragOverlay dropAnimation={prefersReducedMotion() ? null : undefined}>
            {activeItem && <CardPreview item={activeItem} />}
          </DragOverlay>
        </DndContext>
        )}
        <ActivityPanel open={activityOpen} onClose={() => setActivityOpen(false)}
          columns={columns} sprintId={idNum} panelId={activityPanelId} />
      </div>
    </div>
  )
}
