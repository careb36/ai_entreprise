import { forwardRef } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { ChevronRight, Menu, Search } from 'lucide-react'
import { LanguageSwitcher } from './LanguageSwitcher'
import { StatusPill } from './StatusPill'
import { UserMenu } from './UserMenu'
import { activeItem, type NavGroup, type NavItem } from './navItems'
import { NotificationBell } from '../NotificationBell'
import { SupportBot } from '../SupportBot'
import { TRAIL_SLOT_ID } from '../Breadcrumbs'

interface TopbarProps {
  groups: NavGroup[]
  personal: NavItem[]
  drawerOpen: boolean
  onOpenDrawer: () => void
  onOpenPalette: () => void
}

/**
 * The slim bar above the page (48px): on a phone the menu button that opens
 * the sidebar drawer, where you are (the group and the page), then search,
 * language, the services' health as a dot, notifications, the support
 * assistant and the person's menu. Nothing floats over the page.
 */
export const Topbar = forwardRef<HTMLButtonElement, TopbarProps>(function Topbar(props, menuButtonRef) {
  const { t } = useTranslation()
  const location = useLocation()
  const item = activeItem(location.pathname, [...props.groups.flatMap(group => group.items), ...props.personal])
  // A flat group has no name of its own to show: its pages are the top level.
  const group = props.groups.find(candidate => !candidate.flat && candidate.items.includes(item as NavItem))

  return (
    <header className="flex h-12 shrink-0 items-center gap-1 border-b border-border bg-canvas px-2 md:px-4">
      <button ref={menuButtonRef} type="button" onClick={props.onOpenDrawer}
        aria-label={t('nav.openMenu', { defaultValue: 'Open menu' })} aria-controls="app-sidebar" aria-expanded={props.drawerOpen}
        className="btn-ghost btn-icon h-8 w-8 md:hidden">
        <Menu size={18} aria-hidden="true" />
      </button>
      {/* A page inside another draws its own trail here (Breadcrumbs); every
          other page shows its group and name. One of the two, never both. */}
      <div id={TRAIL_SLOT_ID} className="peer min-w-0 flex-1 empty:hidden" />
      <p className="flex min-w-0 flex-1 items-center gap-1.5 text-sm peer-[:not(:empty)]:hidden">
        {group && <span className="hidden truncate text-fg-muted sm:inline">{group.label}</span>}
        {group && <ChevronRight size={14} aria-hidden="true" className="hidden shrink-0 text-fg-subtle sm:inline" />}
        {item && <span className="truncate font-medium text-fg">{item.label}</span>}
      </p>
      <div className="flex shrink-0 items-center gap-0.5 md:gap-1">
        <button type="button" onClick={props.onOpenPalette} aria-label={t('shell.search')} title={t('shell.search')}
          aria-keyshortcuts="Control+K Meta+K" className="btn-tool w-8 justify-center px-0 md:hidden">
          <Search size={16} aria-hidden="true" />
        </button>
        <span className="hidden md:inline-flex"><LanguageSwitcher /></span>
        <StatusPill t={t} />
        <NotificationBell enabled />
        <SupportBot />
        <UserMenu />
      </div>
    </header>
  )
})

/** The bar before sign-in: the brand, the language and the support assistant, no navigation. */
export function PublicTopbar() {
  return (
    <header className="flex h-12 shrink-0 items-center gap-2 border-b border-border bg-canvas px-3 md:px-5">
      <Link to="/login" className="flex items-center gap-2 rounded-md">
        <img src="/fabrique-icon.svg" alt="" width={24} height={24} className="rounded-md" />
        <span className="text-sm font-semibold text-fg">La Fabrique</span>
      </Link>
      <div className="ml-auto flex items-center gap-1">
        <LanguageSwitcher />
        <SupportBot />
      </div>
    </header>
  )
}
