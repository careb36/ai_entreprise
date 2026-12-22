import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { setOnRateLimited, setOnUnauthorized } from '../services/api'
import { useAuthStore } from '../store/useAuthStore'
import { useToastStore } from '../store/toastStore'
import { STORAGE_KEY_SIDEBAR } from '../lib/constants'
import { Sidebar } from '../components/shell/Sidebar'
import { PublicTopbar, Topbar } from '../components/shell/Topbar'
import { CommandPalette, useCommandPaletteShortcut } from '../components/shell/CommandPalette'
import { activeItem, useShellDestinations } from '../components/shell/navItems'
import { useDocumentTitle } from '../components/shell/useDocumentTitle'
import { readStored, writeStored } from '../components/shell/useMenuButton'
import { useIsPhone } from '../components/shell/useIsPhone'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { ToastContainer } from '../components/Toast'
import { RouteAnnouncer } from '../components/shell/RouteAnnouncer'
import { AppRoutes } from './AppRoutes'

interface SidebarPreference {
  collapsed: boolean
  closedGroups: string[]
}

const DEFAULT_PREFERENCE: SidebarPreference = { collapsed: false, closedGroups: ['company', 'settings'] }

// ── App shell ─────────────────────────────────────────────────────────────────

/**
 * The page around every route (docs/contexts/frontend.md, App shell): signed
 * in, the sidebar, the top bar, the routes inside an error boundary and the
 * command palette; before sign-in, a bar with the brand only. It also sends an
 * expired session to the login page and follows the desktop app's native menu.
 */
export function AppLayout() {
  const navigate = useNavigate()
  const location = useLocation()
  const { t } = useTranslation()
  const expiresAt = useAuthStore(state => state.expiresAt)
  const authenticated = Boolean(expiresAt && expiresAt > Date.now())
  const [preference, setPreference] = useState<SidebarPreference>(() => readStored(STORAGE_KEY_SIDEBAR, DEFAULT_PREFERENCE))
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const menuButtonRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    setOnUnauthorized(() => {
      if (window.location.pathname === '/login') return
      const from = `${window.location.pathname}${window.location.search}${window.location.hash}`
      navigate(`/login?from=${encodeURIComponent(from)}`, { replace: true })
    })
    return () => setOnUnauthorized(null)
  }, [navigate])

  // The caller's request budget is spent: said once, for as long as it lasts.
  useEffect(() => {
    setOnRateLimited(count => useToastStore.getState().push({
      variant: 'warning', message: t('errors.rateLimited', { count }), duration: count * 1000,
    }))
    return () => setOnRateLimited(null)
  }, [t])

  // Desktop app: the native "Factory" menu asks the renderer to navigate.
  useEffect(() => {
    const onNavigate = window.electronAPI?.onNavigate
    if (!onNavigate) return
    return onNavigate(path => {
      if (path.startsWith('/')) navigate(path)
    })
  }, [navigate])

  // A fallback: any other navigation (the native menu, a link in the page) closes the drawer too.
  useEffect(() => setDrawerOpen(false), [location.pathname])

  const updatePreference = (change: (current: SidebarPreference) => SidebarPreference) => {
    setPreference(current => {
      const next = change(current)
      writeStored(STORAGE_KEY_SIDEBAR, next)
      return next
    })
  }
  // Every way of closing the drawer (a link, even to the current page, the
  // close button, Escape, the backdrop) comes here and gives focus back to
  // the menu button, once the page behind is no longer inert.
  const restoreFocus = useRef(false)
  const closeDrawer = useCallback(() => {
    restoreFocus.current = true
    setDrawerOpen(false)
  }, [])
  useEffect(() => {
    if (drawerOpen || !restoreFocus.current) return
    restoreFocus.current = false
    menuButtonRef.current?.focus()
  }, [drawerOpen])
  const togglePalette = useCallback(() => {
    if (authenticated) setPaletteOpen(open => !open)
  }, [authenticated])
  useCommandPaletteShortcut(togglePalette)

  const skipLink = (
    <a href="#main-content"
      className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-2 focus:z-50 focus:rounded-md focus:bg-surface-raised focus:px-3 focus:py-1.5 focus:text-sm focus:text-fg focus:ring-2 focus:ring-focus">
      {t('nav.skipToContent')}
    </a>
  )
  // The page scrolls inside <main>, so a page's sticky toolbar
  // (components/ui/Toolbar) sticks right under the top bar. Its scroll
  // padding keeps a control that takes focus out from under that toolbar
  // (WCAG 2.2 SC 2.4.11, technique C43).
  const main = (
    <main id="main-content" tabIndex={-1} className="min-h-0 flex-1 scroll-pt-14 overflow-auto focus:outline-hidden">
      <ErrorBoundary resetKey={location.pathname}>
        <AppRoutes />
      </ErrorBoundary>
    </main>
  )

  // The route announcer sits beside the frame, so it outlives the switch
  // from the sign-in frame to the shell (issue #858).
  return (
    <>
      {authenticated
        ? <ShellFrame skipLink={skipLink} main={main} preference={preference} updatePreference={updatePreference}
            drawerOpen={drawerOpen} openDrawer={() => setDrawerOpen(true)} closeDrawer={closeDrawer}
            paletteOpen={paletteOpen} setPaletteOpen={setPaletteOpen} menuButtonRef={menuButtonRef} />
        : <PublicFrame skipLink={skipLink} main={main} />}
      <RouteAnnouncer />
    </>
  )
}

function PublicFrame({ skipLink, main }: { skipLink: React.ReactNode; main: React.ReactNode }) {
  useDocumentTitle(null)
  return (
    <div className="relative flex h-dvh flex-col bg-canvas">
      {skipLink}
      <PublicTopbar />
      {main}
      <ToastContainer />
    </div>
  )
}

function ShellFrame(props: {
  skipLink: React.ReactNode
  main: React.ReactNode
  preference: SidebarPreference
  updatePreference: (change: (current: SidebarPreference) => SidebarPreference) => void
  drawerOpen: boolean
  openDrawer: () => void
  closeDrawer: () => void
  paletteOpen: boolean
  setPaletteOpen: (open: boolean) => void
  menuButtonRef: React.RefObject<HTMLButtonElement>
}) {
  const { t } = useTranslation()
  const { groups, personal, palette } = useShellDestinations()
  const { preference, updatePreference } = props
  const location = useLocation()
  // The palette names every page, Settings' included: the most precise title.
  useDocumentTitle(activeItem(location.pathname, [...palette.flatMap(group => group.items), ...personal])?.label ?? null)
  const phone = useIsPhone()
  const contentRef = useRef<HTMLDivElement>(null)
  // On a phone the open drawer is modal: the page behind it is inert (no
  // focus, no clicks, hidden from screen readers). Never on a desktop.
  // A child's effects run before its parent's, so this lifts `inert` before
  // AppLayout gives focus back to the menu button.
  useEffect(() => {
    const content = contentRef.current
    if (!content) return
    if (props.drawerOpen && phone) content.setAttribute('inert', '')
    else content.removeAttribute('inert')
  }, [props.drawerOpen, phone])
  const openPalette = () => {
    props.closeDrawer()
    props.setPaletteOpen(true)
  }

  return (
    <div className="relative flex h-dvh bg-canvas">
      {props.skipLink}
      <Sidebar groups={groups} collapsed={preference.collapsed} closedGroups={preference.closedGroups}
        onToggleCollapsed={() => updatePreference(current => ({ ...current, collapsed: !current.collapsed }))}
        onToggleGroup={id => updatePreference(current => ({
          ...current,
          closedGroups: current.closedGroups.includes(id) ? current.closedGroups.filter(g => g !== id) : [...current.closedGroups, id],
        }))}
        drawerOpen={props.drawerOpen} onCloseDrawer={props.closeDrawer} onOpenPalette={openPalette} />
      {props.drawerOpen && (
        <button type="button" tabIndex={-1} aria-label={t('nav.closeMenu', { defaultValue: 'Close menu' })} onClick={props.closeDrawer}
          className="fixed inset-0 z-30 bg-canvas/70 md:hidden" />
      )}
      <div ref={contentRef} data-shell-content className="flex min-w-0 flex-1 flex-col">
        <Topbar ref={props.menuButtonRef} groups={groups} personal={personal} drawerOpen={props.drawerOpen}
          onOpenDrawer={props.openDrawer} onOpenPalette={openPalette} />
        {props.main}
      </div>
      <CommandPalette open={props.paletteOpen} onClose={() => props.setPaletteOpen(false)} groups={palette} personal={personal} />
      <ToastContainer />
    </div>
  )
}
