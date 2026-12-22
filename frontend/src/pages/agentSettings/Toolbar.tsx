import type { Dispatch, SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import { Plus, RefreshCw, Search, X } from 'lucide-react'
import { useRoleLabel } from '../../lib/sprintTeam'
import { Button, Input, SegmentedFilter, Toolbar as BarGroup, type SegmentedOption } from '../../components/ui'

const ALL = '__all__'

/** Search, refresh, the new-agent button and the role presets, in the board's toolbar. */
export function Toolbar({
  searchQuery, setSearchQuery, refetch, readOnly, creatorOpen, onToggleCreator, filterChips, activeRoleFilter,
  setActiveRoleFilter, allAgentsCount, roleCounts,
}: {
  searchQuery: string
  setSearchQuery: (value: string) => void
  refetch: () => void
  readOnly: boolean
  creatorOpen: boolean
  onToggleCreator: () => void
  filterChips: string[]
  activeRoleFilter: string | null
  setActiveRoleFilter: Dispatch<SetStateAction<string | null>>
  allAgentsCount: number
  roleCounts: Map<string, number>
}) {
  const { t } = useTranslation()
  const roleLabel = useRoleLabel()
  const options: SegmentedOption<string>[] = [
    { value: ALL, label: t('agentsConfig.filterAll'), count: allAgentsCount },
    ...filterChips.map(role => ({ value: role, label: roleLabel(role), count: roleCounts.get(role) })),
  ]
  return (
    <BarGroup label={t('agentsConfig.toolbarLabel')} sticky>
      <div className="relative min-w-56 flex-1">
        <Search size={13} aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-muted" />
        <Input
          size="sm"
          type="search"
          aria-label={t('agentsConfig.searchPlaceholder')}
          className="pl-8 pr-8"
          value={searchQuery}
          onChange={e => setSearchQuery(e.target.value)}
          placeholder={t('agentsConfig.searchPlaceholder')}
        />
        {searchQuery && (
          <button
            type="button"
            aria-label={t('agentsConfig.clearSearch')}
            onClick={() => setSearchQuery('')}
            className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-1 text-fg-muted hover:text-fg"
          >
            <X size={13} aria-hidden="true" />
          </button>
        )}
      </div>
      {filterChips.length > 0 && (
        <SegmentedFilter label={t('agentsConfig.roleFilterLabel')} options={options} value={activeRoleFilter ?? ALL}
          onChange={value => setActiveRoleFilter(prev => (value === ALL || prev === value ? null : value))} />
      )}
      <Button variant="ghost" size="sm" icon={RefreshCw} onClick={() => refetch()}>{t('agentsConfig.refresh')}</Button>
      {!readOnly && (
        <Button variant={creatorOpen ? 'secondary' : 'primary'} icon={creatorOpen ? X : Plus} onClick={onToggleCreator} aria-expanded={creatorOpen}>
          {creatorOpen ? t('agentsConfig.closeCreator') : t('agentsConfig.newAgent')}
        </Button>
      )}
    </BarGroup>
  )
}
