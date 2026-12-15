import { useTranslation } from 'react-i18next'
import { Layers, RotateCcw, Search, X } from 'lucide-react'
import type { AgentIdentity } from './identity'
import type { getEventTypes } from './format'
import type { FeedFilters } from './useFeed'
import { Button, Input, Select } from '../ui'

/**
 * The room's top bar: the sprint by its name (the id only while the board
 * loads), its scope, the stream's connection as a dot and a word, the feed's
 * filters and who has written.
 */
export function TopBar({ sprintId, sprintName, scopeSize, isConnected, filters, eventTypes, onlineAgents }: {
  sprintId: string
  sprintName?: string
  scopeSize?: string
  isConnected: boolean
  filters: FeedFilters
  eventTypes: ReturnType<typeof getEventTypes>
  onlineAgents: AgentIdentity[]
}) {
  const { t } = useTranslation()
  const connection = isConnected ? t('glassroom.connected') : t('glassroom.disconnected')
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-border bg-surface px-4 py-2">
      <h2 className="min-w-0 truncate text-md font-semibold text-fg">
        {sprintName || t('glassroom.sprintLabel', { id: sprintId })}
      </h2>
      {scopeSize && (
        <span className="inline-flex items-center gap-1 text-xs font-medium text-fg-muted" title={t('glassroom.scopeTitle')}>
          <Layers size={12} aria-hidden="true" />
          {t('glassroom.scopeValue', { size: scopeSize })}
        </span>
      )}
      {/* A status: a dropped or restored stream is read out (WCAG 2.2 SC 4.1.3). */}
      <span role="status" className={`inline-flex items-center gap-1.5 text-xs font-medium ${isConnected ? 'text-success' : 'text-danger'}`}>
        <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${isConnected ? 'bg-success' : 'bg-danger'}`} />
        {connection}
      </span>

      <div className="flex flex-wrap items-center gap-1.5 sm:ml-2">
        <div className="relative">
          <Search size={12} aria-hidden="true" className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-fg-subtle" />
          <Input
            size="sm"
            type="search"
            aria-label={t('glassroom.searchLabel')}
            placeholder={t('glassroom.searchPlaceholder')}
            value={filters.searchText}
            onChange={e => filters.setSearchText(e.target.value)}
            className="w-40 pl-7 pr-6"
          />
          {filters.searchText && (
            <button type="button" aria-label={t('glassroom.clearSearch')} onClick={() => filters.setSearchText('')}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-sm text-fg-subtle hover:text-fg focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus">
              <X size={12} aria-hidden="true" />
            </button>
          )}
        </div>
        <Select size="sm" aria-label={t('glassroom.filterAgentLabel')} value={filters.filterAgent}
          onChange={e => filters.setFilterAgent(e.target.value)} className="w-auto">
          <option value="">{t('glassroom.allAgents')}</option>
          {onlineAgents.map(a => <option key={a.label} value={a.label}>{a.label}</option>)}
        </Select>
        <Select size="sm" aria-label={t('glassroom.filterTypeLabel')} value={filters.filterType}
          onChange={e => filters.setFilterType(e.target.value)} className="w-auto">
          {eventTypes.map(et => <option key={et.value} value={et.value}>{et.label}</option>)}
        </Select>
        {filters.isFiltered && (
          <Button variant="ghost" size="sm" icon={RotateCcw} onClick={filters.clearFilters}>
            {t('glassroom.clearFilters')}
          </Button>
        )}
      </div>

      {onlineAgents.length > 0 && (
        <div className="ml-auto flex gap-1" aria-label={t('glassroom.presentAgents', { count: onlineAgents.length })} role="img">
          {onlineAgents.slice(0, 5).map((a, i) => (
            <span key={`${a.label}-${i}`} title={a.label} aria-hidden="true"
              className={`flex h-6 w-6 items-center justify-center rounded-md text-xs font-semibold ring-1 ring-surface ${a.bg} ${a.color}`}>
              {a.initials}
            </span>
          ))}
          {onlineAgents.length > 5 && (
            <span aria-hidden="true" className="flex h-6 w-6 items-center justify-center rounded-md bg-neutral-subtle text-xs font-semibold text-fg-muted ring-1 ring-surface">
              +{onlineAgents.length - 5}
            </span>
          )}
        </div>
      )}
    </div>
  )
}
