import { useEffect, useRef } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ChevronRight, PanelLeftClose, PanelLeftOpen, Search, X } from 'lucide-react'
import { useAppStore } from '../../store/useAppStore'
import { useInbox } from '../../hooks/useQueries'
import { useNotificationCount } from '../../hooks/useNotifications'
import { CompanySwitcher } from './CompanySwitcher'
import { trapTab, useIsPhone } from './useIsPhone'
import { activeItem, type NavBadge, type NavGroup, type NavItem } from './navItems'

const MAC_SHORTCUT = '⌘K'

export interface SidebarProps {
  groups: NavGroup[]
  /** Desktop: icons only. */
  collapsed: boolean
  onToggleCollapsed: () => void
  /** Groups the person folded. */
  closedGroups: string[]
  onToggleGroup: (id: string) => void
  /** Phone: the drawer is open. */
  drawerOpen: boolean
  onCloseDrawer: () => void
  onOpenPalette: () => void
}

function useBadgeCounts(): Record<NavBadge, number> {
  const companyId = useAppStore(state => state.companyId)
  const inbox = useInbox(companyId)
  const unread = useNotificationCount(true)
  return { review: inbox.data?.total ?? 0, notifications: unread.isError ? 0 : unread.data?.unread ?? 0 }
}

function SidebarLink({ item, current, collapsed, count, onChoose }: {
  item: NavItem; current: boolean; collapsed: boolean; count: number
  /** In the phone drawer: close it (focus back on the menu button), even for the current page. */
  onChoose?: () => void
}) {
  const { t } = useTranslation()
  const Icon = item.icon
  const countLabel = item.badge === 'review'
    ? t('inbox.navCount', { count, defaultValue: '{{count}} waiting for you' })
    : t('personalNotifications.bellUnread', { count })
  return (
    <Link to={item.to} aria-current={current ? 'page' : undefined} title={collapsed ? item.label : undefined} onClick={onChoose}
      className={`sidebar-link ${current ? 'sidebar-link-current' : ''} ${collapsed ? 'justify-center px-0' : ''}`}>
      <span className="relative flex shrink-0">
        <Icon size={16} aria-hidden="true" />
        {collapsed && count > 0 && <span aria-hidden="true" className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-accent ring-2 ring-canvas-subtle" />}
      </span>
      <span className={collapsed ? 'sr-only' : 'min-w-0 flex-1 truncate'}>{item.label}</span>
      {count > 0 && (
        <span className={collapsed ? 'sr-only' : 'sidebar-count'}>
          <span aria-hidden="true">{count > 99 ? '99+' : count}</span>
          <span className="sr-only">{countLabel}</span>
        </span>
      )}
    </Link>
  )
}

/**
 * The app's navigation (Linear's and Vercel's sidebar): the company switcher,
 * a search button for the command palette, then the destinations in named
 * groups, each foldable. On a desktop it collapses to icons; on a phone it is
 * a drawer over the page that Escape, the close button or the backdrop close.
 */
export function Sidebar(props: SidebarProps) {
  const { groups, collapsed, closedGroups, drawerOpen } = props
  const { t } = useTranslation()
  const location = useLocation()
  const counts = useBadgeCounts()
  const closeRef = useRef<HTMLButtonElement>(null)
  const asideRef = useRef<HTMLElement>(null)
  const phone = useIsPhone()
  const items = groups.flatMap(group => group.items)
  const current = activeItem(location.pathname, items)
  // On a phone the drawer is always the full sidebar.
  const iconsOnly = collapsed && !drawerOpen
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? MAC_SHORTCUT : t('shell.searchShortcut')

  useEffect(() => {
    if (drawerOpen) closeRef.current?.focus()
  }, [drawerOpen])

  return (
    <aside id="app-sidebar"
      aria-label={t('nav.sidebar')}
      ref={asideRef}
      onKeyDown={event => {
        if (!drawerOpen) return
        if (event.key === 'Escape') props.onCloseDrawer()
        // The open drawer is modal on a phone: Tab stays inside it.
        else if (phone && asideRef.current) trapTab(event, asideRef.current)
      }}
      className={`fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-border bg-canvas-subtle transition-transform duration-200 motion-reduce:transition-none
        md:static md:z-auto md:translate-x-0 md:visible ${drawerOpen ? 'translate-x-0 shadow-raised' : '-translate-x-full invisible'}
        ${collapsed ? 'md:w-14' : 'md:w-60'}`}>
      <div className={`flex items-center gap-1 p-2 ${iconsOnly ? 'md:flex-col' : ''}`}>
        <div className="min-w-0 flex-1 md:w-full"><CompanySwitcher collapsed={iconsOnly} /></div>
        <button ref={closeRef} type="button" onClick={props.onCloseDrawer} aria-label={t('nav.closeMenu', { defaultValue: 'Close menu' })}
          className="btn-ghost btn-icon h-8 w-8 md:hidden">
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      <div className="px-2 pb-2">
        <button type="button" onClick={props.onOpenPalette} title={iconsOnly ? t('shell.search') : undefined}
          aria-keyshortcuts="Control+K Meta+K"
          className={`focus-ring flex h-8 w-full items-center gap-2 rounded-md border border-border bg-canvas px-2 text-sm text-fg-muted transition-colors hover:border-border-strong hover:text-fg motion-reduce:transition-none ${iconsOnly ? 'md:justify-center md:px-0' : ''}`}>
          <Search size={14} aria-hidden="true" className="shrink-0" />
          <span className={iconsOnly ? 'md:sr-only' : 'flex-1 text-left'}>{t('shell.search')}</span>
          {!iconsOnly && <kbd aria-hidden="true" className="hidden rounded border border-border px-1 font-sans text-xs text-fg-muted md:inline">{shortcut}</kbd>}
        </button>
      </div>
      <nav aria-label={t('nav.mainNavigation', { defaultValue: 'Main navigation' })} className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {groups.filter(group => group.items.length > 0).map((group, index) => {
          // A folded group still opens when the current page is in it.
          const holdsCurrent = group.items.some(item => item === current)
          const open = iconsOnly || holdsCurrent || !closedGroups.includes(group.id)
          const listId = `sidebar-group-${group.id}`
          // A group, not a landmark: the navigation is the landmark, and a
          // region per group would repeat a name the Settings sub-navigation
          // also uses ("Company"), WCAG 2.2 SC 1.3.1.
          return (
            <div role="group" key={group.id} className="mt-3 first:mt-1" aria-labelledby={`${listId}-label`}>
              {iconsOnly ? (
                <h2 id={`${listId}-label`} className="sr-only">{group.label}</h2>
              ) : (
                <h2 id={`${listId}-label`} className="mb-0.5">
                  <button type="button" aria-expanded={open} aria-controls={listId} disabled={holdsCurrent}
                    onClick={() => props.onToggleGroup(group.id)}
                    className="focus-ring flex h-6 w-full items-center gap-1 rounded px-2 text-xs font-medium text-fg-muted hover:text-fg disabled:cursor-default disabled:hover:text-fg-muted">
                    {group.label}
                    <ChevronRight size={12} aria-hidden="true" className={`transition-transform motion-reduce:transition-none ${open ? 'rotate-90' : ''}`} />
                  </button>
                </h2>
              )}
              {iconsOnly && index > 0 && <div aria-hidden="true" className="mx-2 mb-1 hidden border-t border-border md:block" />}
              {open && (
                <ul id={listId} className="space-y-px">
                  {group.items.map(item => (
                    <li key={item.to}>
                      <SidebarLink item={item} current={item === current} collapsed={iconsOnly}
                        count={item.badge ? counts[item.badge] : 0}
                        onChoose={drawerOpen ? props.onCloseDrawer : undefined} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )
        })}
      </nav>
      <div className="hidden border-t border-border p-2 md:block">
        <button type="button" onClick={props.onToggleCollapsed} aria-expanded={!collapsed} aria-controls="app-sidebar"
          title={collapsed ? t('shell.expandSidebar') : undefined}
          className={`sidebar-link w-full ${collapsed ? 'justify-center px-0' : ''}`}>
          {collapsed ? <PanelLeftOpen size={16} aria-hidden="true" /> : <PanelLeftClose size={16} aria-hidden="true" />}
          <span className={collapsed ? 'sr-only' : ''}>{collapsed ? t('shell.expandSidebar') : t('shell.collapseSidebar')}</span>
        </button>
      </div>
    </aside>
  )
}
