import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { CornerDownLeft, LayoutDashboard, ListTodo, Search, type LucideIcon } from 'lucide-react'
import { useAppStore } from '../../store/useAppStore'
import { useSprints } from '../../hooks/useQueries'
import { useFilteredTasks } from '../../hooks/useTaskViews'
import type { NavGroup, NavItem } from './navItems'

interface Entry {
  key: string
  to: string
  label: string
  hint: string
  icon: LucideIcon
  haystack: string
  id?: number
}

interface Section {
  id: 'pages' | 'sprints' | 'tasks'
  label: string
  entries: Entry[]
}

const EMPTY_QUERY_SPRINTS = 5

/** The value once it has stopped changing for *ms*. */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return settled
}
const MAX_PER_SECTION = 8

/** Every word of the query is in the entry, or a `#12` / `12` names its id. */
export function matches(entry: Pick<Entry, 'haystack' | 'id'>, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  const number = /^#?(\d+)$/.exec(q)
  if (number && entry.id === Number(number[1])) return true
  return q.split(/\s+/).every(word => entry.haystack.includes(word))
}

/** ⌘K on a Mac, Ctrl+K elsewhere, from anywhere in the app. */
export function useCommandPaletteShortcut(toggle: () => void) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        toggle()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [toggle])
}

/**
 * Jump anywhere by typing (Linear's and Vercel's ⌘K): every page the sidebar
 * offers, the company's sprints and its tasks, by name or by `#number`. The
 * input is an ARIA combobox over a listbox: arrows move, Enter opens, Escape
 * closes and focus goes back where it was. Sprints are read while the palette
 * is open; tasks are searched on the server (`GET /v1/tasks?q=`) as you type.
 */
export function CommandPalette({ open, onClose, groups, personal }: {
  open: boolean
  onClose: () => void
  groups: NavGroup[]
  personal: NavItem[]
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const companyId = useAppStore(state => state.companyId)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const returnFocus = useRef<HTMLElement | null>(null)
  const listId = useId()
  const sprints = useSprints(open ? companyId : null)
  // Tasks are searched on the server, before its page is cut, so a company
  // with thousands of tasks still finds the newest by title or #number.
  const searched = useDebounced(query.trim(), 200)
  const tasks = useFilteredTasks(open && companyId !== null && searched !== ''
    ? { companyId, text: searched, orderBy: '-id', limit: MAX_PER_SECTION * 3 }
    : null)

  useEffect(() => {
    if (!open) return
    returnFocus.current = document.activeElement as HTMLElement | null
    setQuery('')
    setActive(0)
    inputRef.current?.focus()
    return () => returnFocus.current?.focus?.()
  }, [open])

  const sections = useMemo<Section[]>(() => {
    const sprintNames = new Map((sprints.data ?? []).map(sprint => [sprint.id, sprint.sprint_name]))
    const pages: Entry[] = [
      ...groups.flatMap(group => group.items.map(item => ({ item, group: group.label }))),
      ...personal.map(item => ({ item, group: t('shell.you') })),
    ].map(({ item, group }) => ({
      key: `page:${item.to}`, to: item.to, label: item.label, hint: group, icon: item.icon,
      haystack: `${item.label} ${group}`.toLowerCase(),
    }))
    const sprintEntries: Entry[] = (sprints.data ?? []).map(sprint => ({
      key: `sprint:${sprint.id}`, to: `/sprints/${sprint.id}`, label: sprint.sprint_name, id: sprint.id,
      hint: `#${sprint.id} · ${t(`dashboard.status.${sprint.status}`, { defaultValue: sprint.status })}`, icon: LayoutDashboard,
      haystack: `${sprint.sprint_name} #${sprint.id}`.toLowerCase(),
    }))
    const taskEntries: Entry[] = (tasks.data?.tasks ?? []).map(task => ({
      key: `task:${task.id}`, to: `/sprints/${task.sprint_id}/tasks/${task.id}`, label: task.title, id: task.id,
      hint: `#${task.id}${sprintNames.has(task.sprint_id) ? ` · ${sprintNames.get(task.sprint_id)}` : ''}`, icon: ListTodo,
      haystack: `${task.title} #${task.id}`.toLowerCase(),
    }))
    const typed = query.trim() !== ''
    return [
      { id: 'pages' as const, label: t('shell.palette.pages'), entries: pages.filter(entry => matches(entry, query)).slice(0, typed ? MAX_PER_SECTION : undefined) },
      { id: 'sprints' as const, label: t('shell.palette.sprints'), entries: sprintEntries.filter(entry => matches(entry, query)).slice(0, typed ? MAX_PER_SECTION : EMPTY_QUERY_SPRINTS) },
      { id: 'tasks' as const, label: t('shell.palette.tasks'), entries: typed ? taskEntries.filter(entry => matches(entry, query)).slice(0, MAX_PER_SECTION) : [] },
    ].filter(section => section.entries.length > 0)
  }, [groups, personal, sprints.data, tasks.data, query, t])

  const flat = sections.flatMap(section => section.entries)
  const current = Math.min(active, Math.max(flat.length - 1, 0))
  const optionId = (index: number) => `${listId}-option-${index}`

  useEffect(() => {
    document.getElementById(optionId(current))?.scrollIntoView?.({ block: 'nearest' })
  })

  if (!open) return null

  function choose(entry: Entry | undefined) {
    if (!entry) return
    onClose()
    navigate(entry.to)
  }

  let index = -1
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-canvas/70 px-4 pt-[12vh] backdrop-blur-xs"
      onPointerDown={event => { if (event.target === event.currentTarget) onClose() }}>
      <div role="dialog" aria-modal="true" aria-label={t('shell.palette.title')}
        className="flex max-h-[70vh] w-full max-w-xl flex-col overflow-hidden rounded-lg border border-border bg-surface-raised shadow-raised">
        <div className="flex items-center gap-2 border-b border-border px-3">
          <Search size={16} aria-hidden="true" className="shrink-0 text-fg-muted" />
          <input ref={inputRef} value={query}
            role="combobox" aria-expanded="true" aria-controls={listId} aria-autocomplete="list"
            aria-activedescendant={flat.length > 0 ? optionId(current) : undefined}
            aria-label={t('shell.palette.label')} placeholder={t('shell.palette.placeholder')}
            onChange={event => { setQuery(event.target.value); setActive(0) }}
            onKeyDown={event => {
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault()
                if (flat.length === 0) return
                setActive((current + (event.key === 'ArrowDown' ? 1 : -1) + flat.length) % flat.length)
              } else if (event.key === 'Enter') {
                event.preventDefault()
                choose(flat[current])
              } else if (event.key === 'Escape') {
                event.preventDefault()
                event.stopPropagation()
                onClose()
              } else if (event.key === 'Tab') {
                // The palette is modal and the input its only stop.
                event.preventDefault()
              }
            }}
            className="h-12 min-w-0 flex-1 bg-transparent text-base text-fg placeholder:text-fg-subtle focus:outline-hidden" />
        </div>
        <div id={listId} role="listbox" aria-label={t('shell.palette.results')} className="min-h-0 flex-1 overflow-y-auto p-1">
          {sections.map(section => (
            <div key={section.id} role="group" aria-labelledby={`${listId}-${section.id}`} className="py-1">
              <div id={`${listId}-${section.id}`} role="presentation" className="px-2.5 pb-1 pt-1.5 text-xs font-medium text-fg-muted">{section.label}</div>
              {section.entries.map(entry => {
                index += 1
                const mine = index
                const Icon = entry.icon
                const selected = mine === current
                return (
                  <div key={entry.key} id={optionId(mine)} role="option" aria-selected={selected} tabIndex={-1}
                    onPointerMove={() => setActive(mine)} onClick={() => choose(entry)}
                    onKeyDown={event => { if (event.key === 'Enter') choose(entry) }}
                    className={`flex cursor-pointer items-center gap-2.5 rounded-md px-2.5 py-2 text-sm ${selected ? 'bg-accent-subtle text-fg' : 'text-fg'}`}>
                    <Icon size={15} aria-hidden="true" className="shrink-0 text-fg-muted" />
                    <span className="min-w-0 flex-1 truncate">{entry.label}</span>
                    <span className="max-w-[45%] shrink-0 truncate text-xs text-fg-muted">{entry.hint}</span>
                    {selected && <CornerDownLeft size={13} aria-hidden="true" className="shrink-0 text-fg-muted" />}
                  </div>
                )
              })}
            </div>
          ))}
          {flat.length === 0 && (
            <p role="status" className="px-3 py-8 text-center text-sm text-fg-muted">{t('shell.palette.noResults', { query: query.trim() })}</p>
          )}
        </div>
        <p className="hidden border-t border-border px-3 py-2 text-xs text-fg-muted sm:block">{t('shell.palette.keys')}</p>
      </div>
    </div>
  )
}
