// The app shell's navigation (issue #793, phase 3): the sidebar's groups and
// their order, capability- and role-gated links, the company switcher, the
// user menu, the phone drawer, the collapsed sidebar, analytics and the sprint
// routes. The command palette is in components/shell/CommandPalette.test.tsx;
// the rest of the app's tests are in App.test.tsx; what they share is in
// test/appFixtures.tsx.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import i18n from 'i18next'
import App from './App'
import { api, ApiError } from './services/api'
import { useAuthStore } from './store/useAuthStore'
import { useAppStore } from './store/useAppStore'
import { useAgentStore } from './store/agentStore'
import { queryClient } from './lib/queryClient'
import { STORAGE_KEY_SIDEBAR } from './lib/constants'
import es from './i18n/es.json'
import { authenticate, installAppTestHooks, render } from './test/appFixtures'
import { PHONE_QUERY } from './components/shell/useIsPhone'

installAppTestHooks()

const mainNav = (name = 'Main navigation') => screen.getByRole('navigation', { name })
const groupLinks = (label: string, name?: string) =>
  within(within(mainNav(name)).getByRole('group', { name: label })).getAllByRole('link').map(link => link.textContent)
const topbar = () => screen.getAllByRole('banner').find(banner => !banner.closest('main'))!
const openEveryGroup = () => localStorage.setItem(STORAGE_KEY_SIDEBAR, JSON.stringify({ collapsed: false, closedGroups: [] }))

describe('app shell', () => {
  it.each([
    ['en', 'Main navigation', ['Work', 'Knowledge', 'Agents and process', 'Insight', 'Administration', 'Settings'], ['Home', 'Review', 'Sprints', 'Evidence']],
    ['es', 'Navegación principal', ['Trabajo', 'Conocimiento', 'Agentes y procesos', 'Análisis', 'Administración', 'Configuración'], ['Inicio', 'Revisión', 'Sprints', 'Evidencia']],
  ])('groups the destinations in %s, the daily work first', async (lang, navName, groups, work) => {
    i18n.addResourceBundle('es', 'translation', es)
    await i18n.changeLanguage(lang)
    authenticate()
    render(<App />)
    const nav = mainNav(navName)
    expect(within(nav).getAllByRole('heading', { level: 2 }).map(heading => heading.textContent)).toEqual(groups)
    expect(groupLinks(groups[0], navName)).toEqual(work)
    expect(within(nav).getAllByRole('link').filter(link => link.getAttribute('aria-current') === 'page')).toHaveLength(1)
  })

  it('has the landmarks, a skip link, and no floating support button', () => {
    authenticate()
    render(<App />)
    expect(topbar()).toBeInTheDocument()
    expect(screen.getByRole('main')).toHaveAttribute('id', 'main-content')
    expect(screen.getByRole('complementary', { name: 'Sidebar' })).toContainElement(mainNav())
    expect(screen.getByRole('link', { name: 'Skip to content' })).toHaveAttribute('href', '#main-content')
    const support = screen.getByTitle('Open Support')
    expect(topbar()).toContainElement(support)
    expect(support.closest('.fixed')).toBeNull()
    expect(screen.getByRole('button', { name: 'Online' })).toBeInTheDocument()
  })

  it.each([
    [false, false], [true, false], [false, true], [true, true],
  ])('shows optional links only for reported capabilities (graph %s, memory %s)', async (agent_graph, memory) => {
    authenticate()
    vi.mocked(api.capabilities).mockResolvedValue({ agent_graph, memory, github: false, auth_required: true })
    render(<App />)
    await waitFor(() => expect(api.capabilities).toHaveBeenCalled())
    await waitFor(() => {
      expect(Boolean(within(mainNav()).queryByRole('link', { name: 'Generate' }))).toBe(agent_graph)
      expect(Boolean(within(mainNav()).queryByRole('link', { name: 'Memory' }))).toBe(memory)
    })
  })

  it('hides optional links while capabilities load or fail, and after a failed refresh', async () => {
    authenticate()
    vi.mocked(api.capabilities).mockResolvedValue({ agent_graph: true, memory: true, github: false, auth_required: true })
    render(<App />)
    expect(within(mainNav()).queryByRole('link', { name: 'Generate' })).not.toBeInTheDocument()
    expect(await within(mainNav()).findByRole('link', { name: 'Generate' })).toBeInTheDocument()
    vi.mocked(api.capabilities).mockRejectedValue(new ApiError(404, 'not available'))
    await act(async () => { await queryClient.invalidateQueries({ queryKey: ['capabilities'] }) })
    await waitFor(() => {
      expect(within(mainNav()).queryByRole('link', { name: 'Generate' })).not.toBeInTheDocument()
      expect(within(mainNav()).queryByRole('link', { name: 'Memory' })).not.toBeInTheDocument()
    })
  })

  it('keeps no-membership onboarding ahead of the landing redirect', async () => {
    authenticate()
    useAuthStore.setState({ memberships: [] })
    render(<App />)
    await waitFor(() => expect(window.location.pathname).toBe('/companies/new'))
  })

  it('opens a page from the sidebar and shows where you are in the top bar', async () => {
    authenticate()
    openEveryGroup()
    vi.spyOn(api, 'getQuotas').mockResolvedValue([{ id: 7, unit: 'Engineering', used: 80, limit: 100 }])
    render(<App />)
    fireEvent.click(within(mainNav()).getByRole('link', { name: 'Quotas' }))
    expect(await screen.findByText('Engineering')).toBeInTheDocument()
    expect(window.location.pathname).toBe('/company/quotas')
    expect(within(mainNav()).getByRole('link', { name: 'Quotas' })).toHaveAttribute('aria-current', 'page')
    expect(topbar()).toHaveTextContent('Insight')
    expect(topbar()).toHaveTextContent('Quotas')
  })

  it('says where a page is once: its own trail in the top bar, in place of the section name', async () => {
    authenticate()
    vi.spyOn(api, 'getAgentRun').mockRejectedValue(new ApiError(404, 'not available'))
    window.history.replaceState(null, '', '/company/findings/3')
    render(<App />)
    const trail = await within(topbar()).findByRole('navigation', { name: 'Breadcrumb' })
    expect(screen.getAllByRole('navigation', { name: 'Breadcrumb' })).toEqual([trail])
    expect(within(trail).getByRole('link', { name: 'Findings' })).toHaveAttribute('href', '/company/findings')
    fireEvent.click(within(trail).getByRole('link', { name: 'Findings' }))
    await waitFor(() => expect(within(topbar()).queryByRole('navigation', { name: 'Breadcrumb' })).not.toBeInTheDocument())
  })

  it('shows on Review how many things wait for a person, and on the bell the unread notifications', async () => {
    vi.mocked(api.getInbox).mockResolvedValue({ blocked_tasks: [], proposals: [], pending_runs: 2, total: 3 })
    vi.spyOn(api, 'getNotificationCount').mockResolvedValue({ unread: 4 })
    authenticate()
    useAppStore.setState({ companyId: 42, companyName: 'Example' })
    render(<App />)
    await waitFor(() => expect(within(mainNav()).getByRole('link', { name: /Review.*3 waiting for you/ })).toBeInTheDocument())
    await waitFor(() => expect(within(topbar()).getByRole('link', { name: /4 unread/ })).toHaveAttribute('href', '/notifications'))
    expect(within(mainNav()).queryByRole('link', { name: /Notifications/ })).not.toBeInTheDocument()
    expect(api.getInbox).toHaveBeenCalledWith(42)
  })

  describe('company switcher', () => {
    it('shows the active company and the role, and closes with Escape', () => {
      authenticate()
      render(<App />)
      const button = screen.getByRole('button', { name: 'Example company Owner' })
      expect(button).toHaveAttribute('aria-haspopup', 'menu')
      expect(button).toHaveTextContent('Owner')
      fireEvent.click(button)
      const menu = screen.getByRole('menu', { name: 'Example company' })
      expect(within(menu).getAllByRole('menuitem').map(item => item.textContent)).toEqual(['New company'])
      expect(within(menu).getByRole('menuitem', { name: 'New company' })).toHaveFocus()
      fireEvent.keyDown(within(menu).getByRole('menuitem', { name: 'New company' }), { key: 'Escape' })
      expect(button).toHaveAttribute('aria-expanded', 'false')
      expect(button).toHaveFocus()
    })

    it('offers switching for several memberships and closes on an outside click', () => {
      authenticate()
      useAuthStore.setState({ memberships: [{ company_id: 1, human_role: 'Owner' }, { company_id: 2, human_role: 'Viewer' }] })
      render(<App />)
      fireEvent.click(screen.getByRole('button', { name: 'Example company Owner' }))
      expect(within(screen.getByRole('menu')).getAllByRole('menuitem').map(item => [item.textContent, item.getAttribute('href')]))
        .toEqual([['Switch company', '/companies/select'], ['New company', '/companies/new']])
      fireEvent.pointerDown(document.body)
      expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    })

    it.each([
      ['en', 'Company 1 Owner'], ['es', 'Empresa 1 Propietario'],
    ])('falls back to a localized company ID when its name is unavailable (%s)', async (lang, label) => {
      i18n.addResourceBundle('es', 'translation', es)
      await i18n.changeLanguage(lang)
      authenticate()
      useAppStore.setState({ companyName: null })
      render(<App />)
      expect(screen.getByRole('button', { name: label })).toHaveAttribute('aria-haspopup', 'menu')
    })

    it.each([
      ['A user', 'person@example.invalid', 'A user'],
      ['', 'person@example.invalid', 'person@example.invalid'],
    ])('uses the user name/email without a company (%s)', (full_name, email, label) => {
      authenticate()
      useAppStore.setState({ companyId: null, companyName: null })
      useAuthStore.setState({ loadingMe: true, user: { full_name, email, user_id: 1 } })
      render(<App />)
      expect(screen.getByRole('button', { name: label })).toHaveAttribute('aria-haspopup', 'menu')
    })
  })

  it('keeps Account, Invitations and Log out in the user menu', async () => {
    authenticate()
    useAuthStore.setState({ user: { user_id: 1, email: 'ana@example.invalid', full_name: 'Ana Pérez' } })
    render(<App />)
    const button = screen.getByRole('button', { name: /your account/i })
    expect(button).toHaveTextContent('AP')
    fireEvent.click(button)
    const menu = screen.getByRole('menu', { name: 'Your account' })
    expect(menu).toHaveTextContent('ana@example.invalid')
    expect(within(menu).getByRole('menuitem', { name: 'Account' })).toHaveAttribute('href', '/account')
    expect(within(menu).getByRole('menuitem', { name: 'Invitations' })).toHaveAttribute('href', '/invitations')
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Log out' }))
    await waitFor(() => expect(window.location.pathname).toBe('/login'))
    expect(useAuthStore.getState().expiresAt).toBeNull()
    expect(screen.queryByRole('navigation', { name: 'Main navigation' })).not.toBeInTheDocument()
  })

  it('skips a menu item hidden at this width with the arrow keys, so Log out is reachable', () => {
    authenticate()
    // The phone-only language item draws no box on a desktop; the others do.
    vi.spyOn(HTMLElement.prototype, 'getClientRects').mockImplementation(function (this: HTMLElement) {
      return (this.textContent === 'Switch to Spanish' ? [] : [{}]) as unknown as DOMRectList
    })
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: /your account/i }))
    // Appearance is the last item before the language one.
    const appearance = screen.getByRole('menuitem', { name: 'Appearance' })
    appearance.focus()
    fireEvent.keyDown(appearance, { key: 'ArrowDown' })
    const logout = screen.getByRole('menuitem', { name: 'Log out' })
    expect(logout).toHaveFocus()
    fireEvent.keyDown(logout, { key: 'ArrowUp' })
    expect(appearance).toHaveFocus()
  })

  // Members, Usage and Audit anchors follow the company's effective role (GitHub, in Settings, too:
  // settings/SettingsRoutes.test.tsx) (a team can
  // raise a Viewer to Manager, never to Owner); the help desk follows the
  // platform's support admin flag, whatever the role.
  it.each([
    ['Owner', undefined, false, ['Usage', 'Members', 'Teams', 'Duties and access', 'Owner actions', 'Single sign-on']],
    ['Manager', undefined, false, ['Usage', 'Members']],
    ['Viewer', 'Manager', false, ['Usage', 'Members']],
    ['Viewer', undefined, false, []],
    ['Viewer', undefined, true, ['Help desk']],
  ] as const)('offers the admin pages a %s (effective %s, support admin: %s) can use', (role, effective, supportAdmin, expected) => {
    authenticate()
    openEveryGroup()
    useAuthStore.setState({
      memberships: [{ company_id: 1, human_role: role, effective_role: effective }],
      user: { user_id: 1, email: 'person@example.invalid', full_name: 'Person', support_admin: supportAdmin },
    })
    render(<App />)
    const gated = { Usage: '/company/usage', Members: '/company/members', Teams: '/company/teams', 'Duties and access': '/company/duties', 'Owner actions': '/company/owner-actions', 'Single sign-on': '/company/sso', 'Help desk': '/support' } as Record<string, string>
    const shown = within(mainNav()).getAllByRole('link').filter(link => (link.textContent ?? '') in gated)
    expect(shown.map(link => [link.textContent, link.getAttribute('href')])).toEqual(expected.map(name => [name, gated[name]]))
  })

  describe('collapsing', () => {
    it('folds a group, remembers it, and never folds the group of the current page', () => {
      authenticate()
      render(<App />)
      const plan = within(mainNav()).getByRole('button', { name: 'Knowledge' })
      expect(plan).toHaveAttribute('aria-expanded', 'true')
      fireEvent.click(plan)
      expect(plan).toHaveAttribute('aria-expanded', 'false')
      expect(within(mainNav()).queryByRole('link', { name: 'Wiki' })).not.toBeInTheDocument()
      expect(JSON.parse(localStorage.getItem(STORAGE_KEY_SIDEBAR)!).closedGroups).toContain('plan')
      // The daily destinations and Settings cannot be folded away.
      expect(within(mainNav()).queryByRole('button', { name: 'Work' })).not.toBeInTheDocument()
      expect(within(mainNav()).getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings')
      // Insight and Administration start folded; opening a page inside one opens it.
      expect(within(mainNav()).getByRole('button', { name: 'Insight' })).toHaveAttribute('aria-expanded', 'false')
      expect(within(mainNav()).getByRole('button', { name: 'Administration' })).toHaveAttribute('aria-expanded', 'false')
      act(() => { fireEvent.click(within(mainNav()).getByRole('button', { name: 'Administration' })) })
      fireEvent.click(within(mainNav()).getByRole('link', { name: 'Members' }))
      expect(within(mainNav()).getByRole('button', { name: 'Administration' })).toBeDisabled()
    })

    it('collapses the sidebar to icons that keep their names, and remembers it', () => {
      authenticate()
      const { unmount } = render(<App />)
      fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }))
      expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false')
      expect(within(mainNav()).getByRole('link', { name: 'Sprints' })).toHaveAttribute('title', 'Sprints')
      expect(JSON.parse(localStorage.getItem(STORAGE_KEY_SIDEBAR)!).collapsed).toBe(true)
      unmount()
      render(<App />)
      expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument()
    })

    it('works when the browser refuses storage', () => {
      authenticate()
      vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
      vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('denied') })
      render(<App />)
      fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }))
      expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument()
    })
  })

  describe('phone drawer', () => {
    // A phone-sized screen, stated rather than assumed: jsdom 31.2 ships a
    // matchMedia that answers as a desktop, so an absent one no longer stands
    // in for a phone.
    const original = Object.getOwnPropertyDescriptor(window, 'matchMedia')
    beforeEach(() => {
      Object.defineProperty(window, 'matchMedia', {
        configurable: true,
        writable: true,
        value: (query: string) => ({
          matches: query === PHONE_QUERY,
          media: query,
          onchange: null,
          addEventListener: () => {},
          removeEventListener: () => {},
          addListener: () => {},
          removeListener: () => {},
          dispatchEvent: () => false,
        }),
      })
    })
    afterEach(() => {
      if (original) Object.defineProperty(window, 'matchMedia', original)
      else delete (window as { matchMedia?: unknown }).matchMedia
    })

    it('opens on the menu button, closes on Escape and gives focus back', async () => {
      i18n.addResourceBundle('es', 'translation', es)
      await i18n.changeLanguage('es')
      authenticate()
      render(<App />)
      const toggle = screen.getByRole('button', { name: 'Abrir menú' })
      expect(toggle).toHaveAttribute('aria-controls', 'app-sidebar')
      expect(toggle).toHaveAttribute('aria-expanded', 'false')
      expect(screen.getByRole('complementary', { name: 'Barra lateral' }).className).toContain('invisible')
      fireEvent.click(toggle)
      expect(toggle).toHaveAttribute('aria-expanded', 'true')
      const sidebar = screen.getByRole('complementary', { name: 'Barra lateral' })
      expect(sidebar.className).toContain('translate-x-0')
      expect(within(sidebar).getByRole('button', { name: 'Cerrar menú' })).toHaveFocus()
      fireEvent.keyDown(within(mainNav('Navegación principal')).getByRole('link', { name: 'Revisión' }), { key: 'Escape' })
      expect(toggle).toHaveAttribute('aria-expanded', 'false')
      expect(toggle).toHaveFocus()
    })

    it('closes on a link to the current page too, giving focus back to the menu button; another page takes focus itself', async () => {
      authenticate()
      window.history.replaceState(null, '', '/evidence')
      render(<App />)
      const toggle = screen.getByRole('button', { name: 'Open menu' })
      fireEvent.click(toggle)
      fireEvent.click(within(mainNav()).getByRole('link', { name: 'Evidence' }))
      expect(toggle).toHaveAttribute('aria-expanded', 'false')
      await waitFor(() => expect(toggle).toHaveFocus())
      fireEvent.click(toggle)
      fireEvent.click(within(mainNav()).getByRole('link', { name: 'Review' }))
      await waitFor(() => expect(window.location.pathname).toBe('/governance'))
      // The route announcer (issue #858) moves focus into the new page.
      await waitFor(() => expect(screen.getByRole('main')).toContainElement(document.activeElement as HTMLElement))
    })

    it('keeps Tab inside the open drawer and makes the page behind it inert', async () => {
      authenticate()
      render(<App />)
      const toggle = screen.getByRole('button', { name: 'Open menu' })
      const content = document.querySelector('[data-shell-content]')!
      expect(content).not.toHaveAttribute('inert')
      fireEvent.click(toggle)
      expect(content).toHaveAttribute('inert')
      const sidebar = screen.getByRole('complementary', { name: 'Sidebar' })
      const controls = Array.from(sidebar.querySelectorAll<HTMLElement>('a[href], button:not([disabled])'))
      const [first, last] = [controls[0], controls[controls.length - 1]]
      last.focus()
      fireEvent.keyDown(last, { key: 'Tab' })
      expect(first).toHaveFocus()
      fireEvent.keyDown(first, { key: 'Tab', shiftKey: true })
      expect(last).toHaveFocus()
      fireEvent.keyDown(last, { key: 'Escape' })
      expect(content).not.toHaveAttribute('inert')
      await waitFor(() => expect(toggle).toHaveFocus())
    })

    it('closes only the company menu on Escape, not the drawer around it', () => {
      authenticate()
      render(<App />)
      const toggle = screen.getByRole('button', { name: 'Open menu' })
      fireEvent.click(toggle)
      const company = screen.getByRole('button', { name: 'Example company Owner' })
      fireEvent.click(company)
      fireEvent.keyDown(screen.getByRole('menuitem', { name: 'New company' }), { key: 'Escape' })
      expect(screen.queryByRole('menu')).not.toBeInTheDocument()
      expect(company).toHaveFocus()
      expect(toggle).toHaveAttribute('aria-expanded', 'true')
    })

    it('closes after choosing a destination', async () => {
      authenticate()
      render(<App />)
      fireEvent.click(screen.getByRole('button', { name: 'Open menu' }))
      fireEvent.click(within(mainNav()).getByRole('link', { name: 'Review' }))
      await waitFor(() => expect(window.location.pathname).toBe('/governance'))
      expect(screen.getByRole('button', { name: 'Open menu' })).toHaveAttribute('aria-expanded', 'false')
    })
  })

  it.each([
    ['/evidence', 'Evidence'],
    ['/evidence/1', 'Evidence'],
    ['/lineage', 'Evidence'],
    ['/governance', 'Review'],
    ['/dashboard', 'Sprints'],
    ['/company/quotas', 'Quotas'],
    ['/company/findings/3', 'Findings'],
    ['/', 'Home'],
    ['/settings/notifications', 'Settings'],
    ['/settings/danger', 'Settings'],
    ['/notifications', null],
    ['/account', null],
    ['/companies/new', null],
  ])('marks at most one current destination at %s', (path, label) => {
    authenticate()
    vi.spyOn(api, 'getAgentRun').mockRejectedValue(new ApiError(404, 'not available'))
    vi.spyOn(api, 'getAgentRunVerifications').mockResolvedValue({ verifications: [] } as never)
    vi.spyOn(api, 'getAgentRunApprovals').mockResolvedValue({ approvals: [] } as never)
    window.history.replaceState(null, '', path)
    render(<App />)
    // The sidebar marks one destination; a Settings page's sub-navigation marks its own page apart.
    const current = Array.from(mainNav().querySelectorAll('[aria-current="page"]'))
    expect(current).toHaveLength(label ? 1 : 0)
    if (label) expect(within(mainNav()).getByRole('link', { name: label })).toBe(current[0])
  })

  it.each(['/dashboard/analytics', '/analytics', '/dashboard/analytics/', '/Dashboard/Analytics'])('nests analytics in the active sprint at %s', async path => {
    authenticate()
    useAppStore.getState().setActiveSprint(7)
    window.history.replaceState(null, '', path)
    vi.spyOn(api, 'getSprintBoard').mockResolvedValue({
      sprint: { id: 7, company_id: 1, sprint_name: 'Hardening', status: 'active', scope_size: 'M' }, columns: {}, total: 0,
    } as never)
    vi.spyOn(api, 'getAnalyticsSummary').mockResolvedValue({} as never)
    render(<App />)
    await waitFor(() => expect(window.location.pathname).toBe('/sprints/7/analytics'))
    expect(within(mainNav()).getByRole('link', { name: 'Sprints' })).toHaveAttribute('aria-current', 'page')
    expect(within(mainNav()).queryByRole('link', { name: 'Analytics' })).not.toBeInTheDocument()
    const tabs = await screen.findByRole('tablist', { name: 'Sprint views' })
    expect(within(tabs).getByRole('tab', { name: 'Analytics' })).toHaveAttribute('aria-selected', 'true')
  })

  describe('sprint routes', () => {
    const sprintBoard = {
      sprint: { id: 7, company_id: 1, sprint_name: 'Hardening', status: 'active', scope_size: 'M', goal: '', start_date: '2026-10-01', item_limit: 8 },
      columns: { todo: [{
        id: 2, sprint_id: 7, title: 'Encrypt credentials', description: 'Deliverable', status: 'todo', priority: 'high',
        assignee: 'Developer', comments: [], created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z',
      }] },
      total: 1,
    }

    beforeEach(() => {
      authenticate()
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404 }))
      vi.spyOn(api, 'getSprintBoard').mockResolvedValue(sprintBoard as never)
      vi.spyOn(api, 'getAnalyticsSummary').mockResolvedValue({} as never)
      vi.spyOn(api, 'getQuotas').mockResolvedValue([])
      vi.spyOn(api, 'getAgents').mockResolvedValue([] as never)
      vi.spyOn(useAgentStore.getState(), 'connect').mockImplementation(() => {})
      vi.spyOn(useAgentStore.getState(), 'disconnect').mockImplementation(() => {})
    })

    it.each([
      ['/dashboard', 7, '/sprints/7'],
      ['/dashboard', null, '/sprints'],
      ['/dashboard/analytics', 7, '/sprints/7/analytics'],
      ['/dashboard/analytics', null, '/sprints'],
      ['/analytics', 7, '/sprints/7/analytics'],
      ['/analytics', null, '/sprints'],
      ['/workspace/7', null, '/sprints/7/live'],
      ['/workspace/7/live', null, '/sprints/7/live'],
      ['/sprint-ops/7', null, '/sprints/7/board'],
      ['/workspace/7/task/2', null, '/sprints/7/tasks/2'],
    ])('redirects %s (active sprint %s) to %s', async (from, active, to) => {
      useAppStore.getState().setActiveSprint(active)
      window.history.replaceState(null, '', from)
      render(<App />)
      await waitFor(() => expect(window.location.pathname).toBe(to))
      expect(within(mainNav()).getByRole('link', { name: 'Sprints' })).toHaveAttribute('aria-current', 'page')
      expect(screen.queryByText('404')).not.toBeInTheDocument()
    })

    it('keeps /task/:taskId working for the active sprint, with a breadcrumb', async () => {
      useAppStore.getState().setActiveSprint(7)
      window.history.replaceState(null, '', '/task/2')
      render(<App />)
      expect(await screen.findByRole('heading', { level: 1, name: 'Encrypt credentials' })).toBeInTheDocument()
      const breadcrumb = screen.getByRole('navigation', { name: 'Breadcrumb' })
      expect(within(breadcrumb).getAllByRole('listitem').map(item => item.textContent)).toEqual(['Sprints', 'Hardening', 'Encrypt credentials'])
      expect(within(mainNav()).getByRole('link', { name: 'Sprints' })).toHaveAttribute('aria-current', 'page')
    })

    it('links Sprints in the sidebar to the sprint list', async () => {
      window.history.replaceState(null, '', '/evidence')
      render(<App />)
      fireEvent.click(within(mainNav()).getByRole('link', { name: 'Sprints' }))
      await waitFor(() => expect(window.location.pathname).toBe('/sprints'))
      expect(await screen.findByRole('heading', { level: 1, name: 'Sprints' })).toBeInTheDocument()
    })
  })

  it('removes the duplicate Glassroom route', async () => {
    authenticate()
    window.history.replaceState(null, '', '/glassroom')
    render(<App />)
    expect(await screen.findByText('404')).toBeInTheDocument()
    expect(screen.queryByLabelText('Sprint ID')).not.toBeInTheDocument()
  })
})
