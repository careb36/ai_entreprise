import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { setOnUnauthorized } from '../services/api'
import { useAuthStore } from '../store/useAuthStore'
import { STORAGE_KEY_SIDEBAR } from '../lib/constants'
import { Sidebar } from '../components/shell/Sidebar'
import { PublicTopbar, Topbar } from '../components/shell/Topbar'
import { CommandPalette, useCommandPaletteShortcut } from '../components/shell/CommandPalette'
import { useShellDestinations } from '../components/shell/navItems'
import { readStored, writeStored } from '../components/shell/useMenuButton'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { ToastContainer } from '../components/Toast'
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

  // Desktop app: the native "Factory" menu asks the renderer to navigate.
  useEffect(() => {
    const onNavigate = window.electronAPI?.onNavigate
    if (!onNavigate) return
    return onNavigate(path => {
      if (path.startsWith('/')) navigate(path)
    })
  }, [navigate])

  // A destination chosen in the drawer closes it.
  useEffect(() => setDrawerOpen(false), [location.pathname])

  const updatePreference = (change: (current: SidebarPreference) => SidebarPreference) => {
    setPreference(current => {
      const next = change(current)
      writeStored(STORAGE_KEY_SIDEBAR, next)
      return next
    })
  }
  const closeDrawer = () => {
    setDrawerOpen(false)
    menuButtonRef.current?.focus()
  }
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
  // (components/ui/Toolbar) sticks right under the top bar.
  const main = (
    <main id="main-content" tabIndex={-1} className="min-h-0 flex-1 overflow-auto focus:outline-none">
      <ErrorBoundary>
        <AppRoutes />
      </ErrorBoundary>
    </main>
  )

  if (!authenticated) {
    return (
      <div className="relative flex h-dvh flex-col bg-canvas">
        {skipLink}
        <PublicTopbar />
        {main}
        <ToastContainer />
      </div>
    )
  }

  return (
    <ShellFrame skipLink={skipLink} main={main} preference={preference} updatePreference={updatePreference}
      drawerOpen={drawerOpen} openDrawer={() => setDrawerOpen(true)} closeDrawer={closeDrawer}
      paletteOpen={paletteOpen} setPaletteOpen={setPaletteOpen} menuButtonRef={menuButtonRef} />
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
  const { groups, personal } = useShellDestinations()
  const { preference, updatePreference } = props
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
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar ref={props.menuButtonRef} groups={groups} personal={personal} drawerOpen={props.drawerOpen}
          onOpenDrawer={props.openDrawer} onOpenPalette={openPalette} />
        {props.main}
      </div>
      <CommandPalette open={props.paletteOpen} onClose={() => props.setPaletteOpen(false)} groups={groups} personal={personal} />
      <ToastContainer />
    </div>
  )
}
