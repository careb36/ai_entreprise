import type { ReactNode, RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Activity, AlertTriangle, Columns3, Hourglass, LayoutList, ListFilter, Maximize2, Minimize2, RefreshCw, Rows3, Search,
  SlidersHorizontal, UserRoundCheck, X, type LucideIcon,
} from 'lucide-react'
import { BOARD_PRESETS, type BoardFilters, type BoardPreset } from '../../lib/kanban'
import { useRoleLabel } from '../../lib/sprintTeam'
import type { BoardDensity } from '../../hooks/useBoardPreferences'
import { CountPill, Field, SegmentedFilter, Select } from '../ui'
import { ToolbarPanel } from './ToolbarPanel'

const PRESET_ICON: Record<BoardPreset, LucideIcon | null> = {
  all: null,
  needsPerson: UserRoundCheck,
  highRisk: AlertTriangle,
  waiting: Hourglass,
}

export interface BoardToolbarProps {
  total: number
  shown: number
  filters: BoardFilters
  onFiltersChange: (filters: BoardFilters) => void
  roles: string[]
  presetCounts: Record<BoardPreset, number>
  /** Conditions the page adds to the board's own filters: their controls and how many apply. */
  extraFilters?: ReactNode
  extraFilterCount?: number
  onClear: () => void
  /** The page's choice of layout (board or list), first in the View panel. */
  layoutControl?: ReactNode
  /** False while a list or a server-filtered result replaces the columns: the column controls are hidden. */
  columnsShown: boolean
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

const OPTION = 'btn-tool w-full justify-start'

/**
 * The board's one row of controls: the search, a Filters panel whose button
 * says how many filters apply, and a View panel for how the tasks are shown.
 * What hides cards is always visible in the row: the count of filters, how
 * many cards are left and the way to clear them.
 */
export function BoardToolbar(props: BoardToolbarProps) {
  const { t } = useTranslation()
  const roleLabel = useRoleLabel()
  const { filters, onFiltersChange } = props
  const set = (patch: Partial<BoardFilters>) => onFiltersChange({ ...filters, ...patch })
  const compact = props.density === 'compact'
  const active = (filters.role ? 1 : 0) + (filters.preset === 'all' ? 0 : 1) + (props.extraFilterCount ?? 0)
  const activeLabel = t('kanbanBoard.toolbar.filtersActive', { count: active })
  const searching = filters.search.trim() !== ''

  return (
    <div role="group" aria-label={t('kanbanBoard.toolbar.label')}
      className="relative flex flex-shrink-0 flex-wrap items-center gap-2 border-b border-surface-700 px-3 py-2">
      <label className="relative flex min-w-0 flex-1 items-center sm:max-w-72">
        <span className="sr-only">{t('kanbanBoard.toolbar.search')}</span>
        <Search size={13} aria-hidden="true" className="pointer-events-none absolute left-2.5 text-fg-subtle" />
        <input ref={props.searchRef} type="search" value={filters.search}
          onChange={e => set({ search: e.target.value })}
          placeholder={t('kanbanBoard.toolbar.searchPlaceholder')} aria-keyshortcuts="/"
          className="input control-sm pl-8 pr-8" />
        <kbd aria-hidden="true" className="pointer-events-none absolute right-2 hidden rounded border border-surface-600 px-1 text-xs text-fg-subtle sm:block">/</kbd>
      </label>

      {(active > 0 || searching) && (
        <div className="order-last flex w-full items-center gap-2 sm:order-none sm:w-auto">
          {props.columnsShown && (
            <span role="status" className="text-xs tabular-nums text-fg-muted">
              {t('kanbanBoard.toolbar.showing', { shown: props.shown, count: props.total })}
            </span>
          )}
          <button type="button" className="btn-tool" onClick={props.onClear}>
            <X size={12} aria-hidden="true" />{t('kanbanBoard.toolbar.clear')}
          </button>
        </div>
      )}

      <div className="ml-auto flex items-center gap-2">
        <ToolbarPanel label={t('kanbanBoard.toolbar.filters')} icon={ListFilter} width="sm:w-[34rem]"
          name={active > 0 ? `${t('kanbanBoard.toolbar.filters')}, ${activeLabel}` : undefined}
          badge={active > 0 ? <CountPill count={active} label={activeLabel} /> : undefined}>
          <SegmentedFilter label={t('kanbanBoard.toolbar.presets')} value={filters.preset}
            onChange={preset => set({ preset })}
            options={BOARD_PRESETS.map(preset => ({
              value: preset,
              label: t(`kanbanBoard.preset.${preset}`),
              icon: PRESET_ICON[preset],
              count: preset === 'all' ? undefined : props.presetCounts[preset],
            }))} />
          <Field inline label={t('kanbanBoard.toolbar.role')}>
            <Select size="sm" className="w-auto" value={filters.role} onChange={e => set({ role: e.target.value })}>
              <option value="">{t('kanbanBoard.toolbar.allRoles')}</option>
              {props.roles.map(role => <option key={role} value={role}>{roleLabel(role)}</option>)}
            </Select>
          </Field>
          {props.extraFilters}
        </ToolbarPanel>

        <ToolbarPanel label={t('kanbanBoard.toolbar.view')} icon={SlidersHorizontal} width="sm:w-72">
          {close => (
            <>
              {props.layoutControl}
              <div className="space-y-0.5">
                {props.columnsShown && (
                  <>
                    <button type="button" className={`${OPTION} ${compact ? 'btn-tool-on' : ''}`}
                      aria-pressed={compact} onClick={() => props.onDensityChange(compact ? 'comfortable' : 'compact')}>
                      {compact ? <Rows3 size={13} aria-hidden="true" /> : <LayoutList size={13} aria-hidden="true" />}
                      {t('kanbanBoard.toolbar.compact')}
                    </button>
                    <button type="button" className={OPTION} onClick={props.onToggleAll}>
                      {props.allCollapsed ? <Maximize2 size={13} aria-hidden="true" /> : <Minimize2 size={13} aria-hidden="true" />}
                      {props.allCollapsed ? t('kanbanBoard.toolbar.expandAll') : t('kanbanBoard.toolbar.collapseAll')}
                    </button>
                    {props.onToggleColumns && (
                      <button type="button" className={`${OPTION} ${props.columnsOpen ? 'btn-tool-on' : ''}`}
                        aria-expanded={!!props.columnsOpen} aria-controls={props.columnsOpen ? props.columnsPanelId : undefined}
                        onClick={() => { close(); props.onToggleColumns?.() }}>
                        <Columns3 size={13} aria-hidden="true" />{t('boardColumns.toolbar')}
                      </button>
                    )}
                  </>
                )}
                <button type="button" className={`${OPTION} ${props.activityOpen ? 'btn-tool-on' : ''}`}
                  aria-expanded={props.activityOpen} aria-controls={props.activityOpen ? props.activityPanelId : undefined}
                  onClick={() => { close(); props.onToggleActivity() }}>
                  <Activity size={13} aria-hidden="true" />{t('kanbanBoard.toolbar.activity')}
                </button>
                <button type="button" className={OPTION} onClick={props.onRefresh} disabled={props.refreshing}>
                  <RefreshCw size={13} aria-hidden="true" className={props.refreshing ? 'animate-spin motion-reduce:animate-none' : ''} />
                  {t('kanban.refresh')}
                </button>
              </div>
              {props.columnsShown && (
                <p className="border-t border-border pt-3 text-xs text-fg-muted">
                  {t('kanbanBoard.dragHint')} {t('kanbanBoard.keyboardHint')}
                </p>
              )}
            </>
          )}
        </ToolbarPanel>
      </div>
    </div>
  )
}
