// WCAG 2.2 AA (issue #844): axe-core over the app shell, the sign-in page, a
// Settings page, the open menus, the command palette, a confirmation dialog
// and the toasts, so a new violation fails here; and the keyboard and
// announcement contracts axe cannot see: a modal dialog's focus, the toasts'
// live region and timing, the page's language and title, reduced motion, and
// the route announcer (issue #858): focus and an announcement on a new page,
// and its heading's focus ring (issue #867); the Sprints empty state (#867).
// The browser audit (both themes, contrast and target size included) is in
// the pull request; contrast is held by src/styles/tokens.contrast.test.ts.
import { useState } from 'react'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { Link, MemoryRouter, Navigate, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as fs from 'fs'
import * as path from 'path'
import i18n from 'i18next'
import App from './App'
import { ConfirmDialog } from './pages/ownerActions/ConfirmDialog'
import { ToastContainer } from './components/Toast'
import { ANNOUNCER_ID, HEADING_WAIT_MS, ROUTE_FOCUS_ATTRIBUTE, RouteAnnouncer } from './components/shell/RouteAnnouncer'
import { TOAST_DURATION_MS, useToastStore } from './store/toastStore'
import { useAuthStore } from './store/useAuthStore'
import { syncDocumentLanguage } from './i18n/documentLanguage'
import type { OwnerActionPreview } from './services/api'
import { authenticate, installAppTestHooks, render } from './test/appFixtures'
import { expectNoAxeViolations } from './test/axe'

installAppTestHooks()

function signIn() {
  authenticate()
  useAuthStore.setState({ user: { user_id: 7, email: 'ada@example.test', full_name: 'Ada Example', support_admin: false } })
}

const preview: OwnerActionPreview = {
  action: 'self_host_container_run',
  params: { checkout_name: 'lf-701' },
  effect: [{ key: 'copy', values: { name: 'lf-701' } }],
  cost: { models: ['PO', 'Developer'], token_budget: 1000, max_seconds: 600 },
  confirmation: 'digest-1',
}

/** A page with a button that opens the confirmation dialog, as an action card does. */
function DialogHarness({ onConfirm = () => {} }: { onConfirm?: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <MemoryRouter>
      <main>
        <h1>Owner actions</h1>
        <button type="button" onClick={() => setOpen(true)}>Run the action</button>
        {open && <ConfirmDialog preview={preview} pending={false} error={null} onConfirm={onConfirm} onClose={() => setOpen(false)} />}
      </main>
    </MemoryRouter>
  )
}

afterEach(() => {
  vi.useRealTimers()
  useToastStore.setState({ toasts: [] })
})

describe('no axe violations, WCAG 2.2 A and AA', () => {
  it('the signed-in shell around the Home page', async () => {
    signIn()
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Home' })
    await expectNoAxeViolations(document.body, { page: true })
  })

  it('the Sprints page with no sprint yet: its empty state and the plan form, headings in order', async () => {
    signIn()
    window.history.replaceState(null, '', '/sprints')
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Sprints' })
    expect(await screen.findByText('No sprints yet')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Launch Sprint' })).toBeInTheDocument()
    await expectNoAxeViolations(document.body, { page: true })
  })

  it('the sign-in page', async () => {
    window.history.replaceState(null, '', '/login')
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Log in' })
    await expectNoAxeViolations(document.body, { page: true })
  })

  it('a Settings page: the sidebar and the sub-navigation name their groups without repeating a landmark', async () => {
    signIn()
    window.history.replaceState(null, '', '/settings/appearance')
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Appearance' })
    await expectNoAxeViolations(document.body, { page: true })
  })

  it('the open user menu and the open command palette', async () => {
    signIn()
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Home' })
    fireEvent.click(screen.getByRole('button', { name: /your account/i }))
    expect(screen.getByRole('menu', { name: 'Your account' })).toBeInTheDocument()
    await expectNoAxeViolations(document.body)
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    expect(await screen.findByRole('dialog', { name: 'Command palette' })).toBeInTheDocument()
    await expectNoAxeViolations(document.body)
  })

  it('the confirmation dialog of an owner action', async () => {
    const { container } = render(<DialogHarness />)
    fireEvent.click(screen.getByRole('button', { name: 'Run the action' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    await expectNoAxeViolations(container)
  })

  it('the toasts', async () => {
    const { container } = render(<ToastContainer />)
    act(() => {
      useToastStore.getState().push({ variant: 'success', message: 'Saved' })
      useToastStore.getState().push({ variant: 'error', message: 'Could not save' })
    })
    await expectNoAxeViolations(container)
  })
})

describe('labels name what the control shows (SC 2.5.3)', () => {
  it('the company switcher, the language switch and the account button start their names with their visible text', async () => {
    signIn()
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Home' })
    expect(screen.getByRole('button', { name: 'Example company Owner' })).toHaveAttribute('aria-haspopup', 'menu')
    expect(screen.getByRole('button', { name: 'EN, switch to Spanish' })).toHaveTextContent('EN')
    expect(screen.getByRole('button', { name: 'AE, Ada Example: your account' })).toHaveTextContent('AE')
  })
})

describe('a modal dialog keeps the keyboard (SC 2.1.1, 2.4.3)', () => {
  it('takes focus, keeps Tab inside, closes on Escape and gives focus back to its opener', () => {
    render(<DialogHarness />)
    const opener = screen.getByRole('button', { name: 'Run the action' })
    opener.focus()
    fireEvent.click(opener)
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveFocus()

    const buttons = within(dialog).getAllByRole('button')
    const first = buttons[0]
    const last = buttons[buttons.length - 1]
    fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true })
    expect(last).toHaveFocus()
    fireEvent.keyDown(last, { key: 'Tab' })
    expect(first).toHaveFocus()
    fireEvent.keyDown(first, { key: 'Tab', shiftKey: true })
    expect(last).toHaveFocus()

    fireEvent.keyDown(last, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
  })
})

describe('toasts are announced and wait for the reader (SC 4.1.3, 2.2.1)', () => {
  it('sit in a live region that is in the page before any message arrives', () => {
    const { container } = render(<ToastContainer />)
    const region = container.querySelector('[aria-live="polite"]')
    expect(region).toBeInTheDocument()
    expect(region).toBeEmptyDOMElement()
    act(() => useToastStore.getState().push({ variant: 'info', message: 'Plan ready' }))
    expect(region).toHaveTextContent('Plan ready')
  })

  it('keeps an error until it is dismissed, and lets another toast go after its time unless pointed at', () => {
    vi.useFakeTimers()
    render(<ToastContainer />)
    act(() => {
      useToastStore.getState().push({ variant: 'error', message: 'Could not save' })
      useToastStore.getState().push({ variant: 'success', message: 'Saved' })
      useToastStore.getState().push({ variant: 'info', message: 'Plan ready' })
    })
    fireEvent.mouseEnter(screen.getByText('Plan ready').closest('div')!)
    act(() => { vi.advanceTimersByTime(TOAST_DURATION_MS + 1000) })
    expect(screen.queryByText('Saved')).not.toBeInTheDocument()
    expect(screen.getByText('Plan ready')).toBeInTheDocument()
    expect(screen.getByText('Could not save')).toBeInTheDocument()

    fireEvent.click(screen.getAllByRole('button', { name: 'Dismiss' })[0])
    expect(screen.queryByText('Could not save')).not.toBeInTheDocument()
  })
})

describe('the page says its language and its name (SC 3.1.1, 2.4.2)', () => {
  it('follows the interface language on <html lang>', async () => {
    const stop = syncDocumentLanguage(i18n)
    try {
      expect(document.documentElement.lang).toBe('en')
      await act(async () => { await i18n.changeLanguage('es') })
      expect(document.documentElement.lang).toBe('es')
    } finally {
      stop()
      await i18n.changeLanguage('en')
    }
  })

  it('titles the tab with the page shown', async () => {
    signIn()
    window.history.replaceState(null, '', '/settings/appearance')
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Appearance' })
    await waitFor(() => expect(document.title).toBe('Appearance · La Fabrique'))
  })
})

/** Pages behind links, as the shell holds them: a heading, a page still loading, a filter, a hash link, a tab. */
function RouteHarness({ initial = '/a' }: { initial?: string }) {
  return (
    <MemoryRouter initialEntries={[initial]}>
      <nav aria-label="Pages">
        <Link to="/a">Go to A</Link>
        <Link to="/b">Go to B</Link>
        <Link to="/loading">Go to a loading page</Link>
        <Link to="/form">Go to a form</Link>
        <Link to="?status=done">Filter</Link>
        <Link to="#notes">Notes</Link>
      </nav>
      <main id="main-content" tabIndex={-1}>
        <div role="tablist" aria-label="Views">
          <Link role="tab" to="/a">Tab A</Link>
          <Link role="tab" to="/b">Tab B</Link>
        </div>
        <Routes>
          <Route path="/" element={<Navigate to="/a" replace />} />
          <Route path="/a" element={<h1>Page A</h1>} />
          <Route path="/b" element={<h1>Page B</h1>} />
          <Route path="/loading" element={<p>Loading</p>} />
          <Route path="/form" element={<><h1>New company</h1><input aria-label="Name" autoFocus /></>} />
        </Routes>
      </main>
      <RouteAnnouncer />
    </MemoryRouter>
  )
}

const announcer = () => document.getElementById(ANNOUNCER_ID)!

describe('a new page takes focus and is announced (SC 2.4.3, 4.1.3)', () => {
  it('moves focus to the new heading and says its name in a polite region that was already in the page', async () => {
    render(<RouteHarness />)
    const region = announcer()
    expect(region).toHaveAttribute('aria-live', 'polite')
    expect(region).toBeEmptyDOMElement()
    fireEvent.click(screen.getByRole('link', { name: 'Go to B' }))
    const heading = screen.getByRole('heading', { level: 1, name: 'Page B' })
    await waitFor(() => expect(heading).toHaveFocus())
    expect(region).toHaveTextContent('Navigated to Page B')
    act(() => heading.blur())
    expect(heading).not.toHaveAttribute('tabindex')
  })

  it('shows the heading\'s focus ring after the keyboard, not after a press (SC 2.4.7, 2.4.13)', async () => {
    render(<RouteHarness />)
    const toB = screen.getByRole('link', { name: 'Go to B' })
    fireEvent.pointerDown(toB)
    fireEvent.click(toB)
    const pageB = screen.getByRole('heading', { level: 1, name: 'Page B' })
    await waitFor(() => expect(pageB).toHaveFocus())
    expect(pageB).toHaveAttribute(ROUTE_FOCUS_ATTRIBUTE, 'hidden')

    const toA = screen.getByRole('link', { name: 'Go to A' })
    toA.focus()
    expect(pageB).not.toHaveAttribute(ROUTE_FOCUS_ATTRIBUTE)
    fireEvent.keyDown(toA, { key: 'Enter' })
    fireEvent.click(toA)
    const pageA = screen.getByRole('heading', { level: 1, name: 'Page A' })
    await waitFor(() => expect(pageA).toHaveFocus())
    expect(pageA).toHaveAttribute(ROUTE_FOCUS_ATTRIBUTE, 'visible')
    fireEvent.pointerDown(pageA)
    expect(pageA).toHaveAttribute(ROUTE_FOCUS_ATTRIBUTE, 'hidden')
    act(() => pageA.blur())
    expect(pageA).not.toHaveAttribute(ROUTE_FOCUS_ATTRIBUTE)
    expect(pageA).not.toHaveAttribute('tabindex')
  })

  it('styles the marked heading with the focus token, and hides the ring otherwise', () => {
    const css = fs.readFileSync(path.resolve(__dirname, 'styles/index.css'), 'utf8')
    expect(css).toMatch(/h1\[data-route-focus='visible'\]:focus \{\s*@apply [^;]*outline-solid outline-\(length:--focus-ring-width\) outline-offset-\(--focus-ring-offset\) outline-focus;/)
    expect(css).toMatch(/h1\[data-route-focus='hidden'\]:focus \{\s*@apply outline-hidden;/)
  })

  it('does nothing on the first load, nor for its redirects', async () => {
    render(<RouteHarness initial="/" />)
    await screen.findByRole('heading', { level: 1, name: 'Page A' })
    await new Promise(resolve => setTimeout(resolve, 20))
    expect(document.body).toHaveFocus()
    expect(announcer()).toBeEmptyDOMElement()
  })

  it('leaves focus alone for a query-string filter, a hash link and a tab', async () => {
    render(<RouteHarness />)
    for (const name of ['Filter', 'Notes']) {
      const link = screen.getByRole('link', { name })
      link.focus()
      fireEvent.click(link)
      await new Promise(resolve => setTimeout(resolve, 20))
      expect(link).toHaveFocus()
    }
    const tab = screen.getByRole('tab', { name: 'Tab B' })
    tab.focus()
    fireEvent.click(tab)
    await screen.findByRole('heading', { level: 1, name: 'Page B' })
    await new Promise(resolve => setTimeout(resolve, 20))
    expect(tab).toHaveFocus()
    expect(announcer()).toBeEmptyDOMElement()
  })

  it('keeps a field the new page focused, and falls back to <main> when no heading comes', async () => {
    render(<RouteHarness />)
    fireEvent.click(screen.getByRole('link', { name: 'Go to a form' }))
    await waitFor(() => expect(announcer()).toHaveTextContent('Navigated to New company'))
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveFocus()

    fireEvent.click(screen.getByRole('link', { name: 'Go to a loading page' }))
    await waitFor(() => expect(screen.getByRole('main')).toHaveFocus(), { timeout: HEADING_WAIT_MS + 1000 })
  })

  it('in the signed-in shell: a sidebar link focuses the page heading, announced in Spanish too, with no axe violation', async () => {
    signIn()
    window.history.replaceState(null, '', '/sprints')
    render(<App />)
    await screen.findByRole('heading', { level: 1, name: 'Sprints' })
    fireEvent.click(screen.getByRole('link', { name: 'Evidence' }))
    const heading = await screen.findByRole('heading', { level: 1, name: 'Evidence' })
    await waitFor(() => expect(heading).toHaveFocus())
    expect(announcer()).toHaveTextContent('Navigated to Evidence')
    await expectNoAxeViolations(document.body, { page: true })
    await act(async () => { await i18n.changeLanguage('es') })
    fireEvent.click(screen.getByRole('link', { name: 'Sprints' }))
    await waitFor(() => expect(announcer()).toHaveTextContent('Has ido a Sprints'))
  })
})

describe('a link into a section of another page', () => {
  it('goes to that section, not only to the page: the planner from Home', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = function (this: Element) { scrolled(this.id) }
    signIn()
    render(<App />)
    fireEvent.click(await screen.findByRole('link', { name: 'Plan a sprint' }))
    await waitFor(() => expect(scrolled).toHaveBeenCalledWith('plan-sprint'))
    expect(document.getElementById('plan-sprint')).toContainElement(document.activeElement as HTMLElement)
    expect(announcer()).toHaveTextContent('Navigated to Sprints')
  })
})

describe('reduced motion stops every animation (SC 2.3.3)', () => {
  it('has one global rule in the stylesheet that ends animations, transitions and smooth scrolling', () => {
    const css = fs.readFileSync(path.resolve(__dirname, 'styles/index.css'), 'utf8')
    const block = /@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n {2}\}/.exec(css)?.[1] ?? ''
    expect(block).toMatch(/\*, \*::before, \*::after/)
    for (const declaration of ['animation-duration: 0.01ms !important', 'animation-iteration-count: 1 !important',
      'transition-duration: 0.01ms !important', 'scroll-behavior: auto !important']) {
      expect(block).toContain(declaration)
    }
  })
})
