import type { RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Activity, AlertTriangle, Columns3, Hourglass, LayoutList, Maximize2, Minimize2, RefreshCw, Rows3, Search, UserRoundCheck, X,
  type LucideIcon,
} from 'lucide-react'
import { BOARD_PRESETS, EMPTY_FILTERS, filtersActive, type BoardFilters, type BoardPreset } from '../../lib/kanban'
import type { BoardDensity } from '../../hooks/useBoardPreferences'
import { SegmentedFilter } from '../ui/SegmentedFilter'

const PRESET_ICON: Record<BoardPreset, LucideIcon | null> = {
  all: null,
  needsPerson: UserRoundCheck,
  highRisk: AlertTriangle,
  waiting: Hourglass,
}

export interface BoardToolbarProps {
  title: string
  total: number
  shown: number
  filters: BoardFilters
  onFiltersChange: (filters: BoardFilters) => void
  roles: string[]
  presetCounts: Record<BoardPreset, number>
  density: BoardDensity
  onDensityChange: (density: BoardDensity) => void
  allCollapsed: boolean
  onToggleAll: () => void
  activityOpen: boolean
  onToggleActivity: () => void
  activityPanelId: string
  onRefresh: () => void
  refreshing: boolean
  searchRef: RefObject<HTMLInputElement>
  /** A Manager's Board → Columns (issue #829, slice 4); absent for everyone else. */
  columnsOpen?: boolean
  onToggleColumns?: () => void
  columnsPanelId?: string
}

const TOOL = 'btn-tool'

/** The board's header: its name, the filters and presets, and the layout controls. */
export function BoardToolbar(props: BoardToolbarProps) {
  const { t } = useTranslation()
  const { filters, onFiltersChange } = props
  const active = filtersActive(filters)
  const set = (patch: Partial<BoardFilters>) => onFiltersChange({ ...filters, ...patch })
  const compact = props.density === 'compact'

  return (
    <div className="flex-shrink-0 space-y-2.5 border-b border-surface-700 px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="flex min-w-0 items-baseline gap-2">
          <h2 className="truncate text-base font-semibold text-fg">{props.title}</h2>
          <span className="text-xs tabular-nums text-fg-subtle">{t('kanbanBoard.toolbar.total', { count: props.total })}</span>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-1">
          <button type="button" className={`${TOOL} ${compact ? 'btn-tool-on' : ''}`}
            aria-pressed={compact} onClick={() => props.onDensityChange(compact ? 'comfortable' : 'compact')}>
            {compact ? <Rows3 size={13} aria-hidden="true" /> : <LayoutList size={13} aria-hidden="true" />}
            <span className="sr-only sm:not-sr-only">{t('kanbanBoard.toolbar.compact')}</span>
          </button>
          <button type="button" className={TOOL} onClick={props.onToggleAll}>
            {props.allCollapsed ? <Maximize2 size={13} aria-hidden="true" /> : <Minimize2 size={13} aria-hidden="true" />}
            <span className="sr-only sm:not-sr-only">{props.allCollapsed ? t('kanbanBoard.toolbar.expandAll') : t('kanbanBoard.toolbar.collapseAll')}</span>
          </button>
          <button type="button" className={`${TOOL} ${props.activityOpen ? 'btn-tool-on' : ''}`}
            aria-expanded={props.activityOpen} aria-controls={props.activityPanelId} onClick={props.onToggleActivity}>
            <Activity size={13} aria-hidden="true" />
            <span>{t('kanbanBoard.toolbar.activity')}</span>
          </button>
          {props.onToggleColumns && (
            <button type="button" className={`${TOOL} ${props.columnsOpen ? 'btn-tool-on' : ''}`}
              aria-expanded={!!props.columnsOpen} aria-controls={props.columnsOpen ? props.columnsPanelId : undefined} onClick={props.onToggleColumns}>
              <Columns3 size={13} aria-hidden="true" />
              <span className="sr-only sm:not-sr-only">{t('boardColumns.toolbar')}</span>
            </button>
          )}
          <button type="button" className={TOOL} onClick={props.onRefresh} disabled={props.refreshing}>
            <RefreshCw size={13} aria-hidden="true" className={props.refreshing ? 'animate-spin motion-reduce:animate-none' : ''} />
            <span className="sr-only sm:not-sr-only">{t('kanban.refresh')}</span>
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <label className="relative flex w-full items-center sm:w-56">
          <span className="sr-only">{t('kanbanBoard.toolbar.search')}</span>
          <Search size={13} aria-hidden="true" className="pointer-events-none absolute left-2.5 text-fg-subtle" />
          <input ref={props.searchRef} type="search" value={filters.search}
            onChange={e => set({ search: e.target.value })}
            placeholder={t('kanbanBoard.toolbar.searchPlaceholder')} aria-keyshortcuts="/"
            className="input control-sm pl-8 pr-8" />
          <kbd aria-hidden="true" className="pointer-events-none absolute right-2 hidden sm:block rounded border border-surface-600 px-1 text-xs text-fg-subtle">/</kbd>
        </label>
        <label className="flex items-center gap-1.5 text-xs text-fg-muted">
          <span className="sr-only">{t('kanbanBoard.toolbar.role')}</span>
          <select value={filters.role} onChange={e => set({ role: e.target.value })}
            className="select control-sm w-auto pr-7">
            <option value="">{t('kanbanBoard.toolbar.allRoles')}</option>
            {props.roles.map(role => (
              <option key={role} value={role}>{t(`teamRoles.${role}`, { defaultValue: role })}</option>
            ))}
          </select>
        </label>
        <SegmentedFilter label={t('kanbanBoard.toolbar.presets')} value={filters.preset}
          onChange={preset => set({ preset })}
          options={BOARD_PRESETS.map(preset => ({
            value: preset,
            label: t(`kanbanBoard.preset.${preset}`),
            icon: PRESET_ICON[preset],
            count: preset === 'all' ? undefined : props.presetCounts[preset],
          }))} />
        {active && (
          <>
            <button type="button" className="btn-ghost btn-sm h-8 gap-1 px-2" onClick={() => onFiltersChange(EMPTY_FILTERS)}>
              <X size={12} aria-hidden="true" />{t('kanbanBoard.toolbar.clear')}
            </button>
            <span className="text-xs tabular-nums text-fg-subtle">
              {t('kanbanBoard.toolbar.showing', { shown: props.shown, count: props.total })}
            </span>
          </>
        )}
      </div>
    </div>
  )
}
