// The Settings area (issue #793, phase 4): every old settings route lands on
// its new page, the sub-navigation's groups with the danger zone last, the
// sidebar and the command palette pointing at the same pages, and deleting
// the company only once its name is typed back.
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import App from '../../App'
import { api } from '../../services/api'
import { useAuthStore } from '../../store/useAuthStore'
import { useAppStore } from '../../store/useAppStore'
import type { CompanyMembership } from '../../services/api'
import { STORAGE_KEY_SIDEBAR } from '../../lib/constants'
import { LEGACY_SETTINGS_ROUTES } from '../../components/shell/settingsSections'
import { authenticate, installAppTestHooks, render } from '../../test/appFixtures'

installAppTestHooks()

const settingsNav = () => screen.getByRole('navigation', { name: 'Settings sections' })
const mainNav = () => screen.getByRole('navigation', { name: 'Main navigation' })

function open(path: string) {
  window.history.replaceState(null, '', path)
  render(<App />)
}

describe('the Settings area', () => {
  it.each(Object.entries(LEGACY_SETTINGS_ROUTES))('redirects %s to %s', async (from, to) => {
    authenticate()
    open(from)
    await waitFor(() => expect(window.location.pathname).toBe(to))
    expect(within(settingsNav()).getAllByRole('link').filter(link => link.getAttribute('aria-current') === 'page')
      .map(link => link.getAttribute('href'))).toEqual([to])
  })

  it('keeps the query and the fragment of an old link (a GitHub callback)', async () => {
    authenticate()
    open('/company/github?installation_id=42&setup_action=install#done')
    await waitFor(() => expect(window.location.pathname).toBe('/settings/github'))
    expect(window.location.search).toBe('?installation_id=42&setup_action=install')
    expect(window.location.hash).toBe('#done')
  })

  it('opens on General, groups the pages and keeps the danger zone last and apart', async () => {
    authenticate()
    open('/settings')
    await waitFor(() => expect(window.location.pathname).toBe('/settings/general'))
    expect(screen.getByRole('heading', { level: 1, name: 'General' })).toBeInTheDocument()
    // The groups are `role="group"` (not landmarks); the phone menu's optgroups are groups too, unlabelled by id.
    const groups = within(settingsNav()).getAllByRole('group').map(group => group.getAttribute('aria-labelledby')).filter(Boolean)
    expect(groups).toEqual(['company', 'agents', 'delivery', 'integrations', 'personal', 'danger'].map(id => `settings-group-${id}`))
    const danger = within(settingsNav()).getByRole('heading', { name: 'Danger zone' }).closest<HTMLElement>('[role="group"]')!
    expect(within(danger).getAllByRole('link').map(link => link.getAttribute('href'))).toEqual(['/settings/danger'])
    // Each former section of the Models page is a page of its own.
    for (const name of ['Providers', 'Models per role', 'Routing policy', 'Git workflow', 'Forge policy', 'Run window', 'Limits', 'Console producers', 'Platform capabilities']) {
      expect(within(settingsNav()).getByRole('link', { name })).toBeInTheDocument()
    }
  })

  it('offers GitHub only to a role that can manage it', async () => {
    authenticate()
    useAuthStore.setState({ memberships: [{ company_id: 1, human_role: 'Viewer' }] })
    open('/settings/general')
    await screen.findByRole('heading', { level: 1, name: 'General' })
    expect(within(settingsNav()).queryByRole('link', { name: 'GitHub' })).not.toBeInTheDocument()
  })

  it('shows a page that does not exist as not found, inside the Settings area', async () => {
    authenticate()
    open('/settings/nowhere')
    expect(await screen.findByRole('navigation', { name: 'Settings sections' })).toBeInTheDocument()
    expect(within(settingsNav()).queryAllByRole('link').filter(link => link.getAttribute('aria-current') === 'page')).toHaveLength(0)
  })

  it('puts one entry per settings group in the sidebar, current on every page of the group', async () => {
    authenticate()
    localStorage.setItem(STORAGE_KEY_SIDEBAR, JSON.stringify({ collapsed: false, closedGroups: [] }))
    open('/settings/run-window')
    const group = await within(mainNav()).findByRole('group', { name: 'Settings' })
    expect(within(group).getAllByRole('link').map(link => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Company', '/settings/general'],
      ['Agents and models', '/settings/providers'],
      ['Delivery', '/settings/git'],
      ['Integrations', '/settings/notifications'],
      ['Personal', '/settings/appearance'],
    ])
    expect(within(group).getByRole('link', { name: 'Delivery' })).toHaveAttribute('aria-current', 'page')
  })

  it('finds every settings page in the command palette', async () => {
    authenticate()
    open('/evidence')
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'run window' } })
    fireEvent.click(await screen.findByRole('option', { name: /Run window/ }))
    await waitFor(() => expect(window.location.pathname).toBe('/settings/run-window'))
  })
})

describe('the danger zone', () => {
  // The account as the backend answers `/me` once the company is gone. The
  // real `loadMe` runs: stubbing it out would leave the deleted company as a
  // membership, which the route guard re-selects and sends home (`/evidence`).
  function deleteCompanyLeaving(remaining: CompanyMembership[]) {
    vi.spyOn(api, 'companyDeletion').mockResolvedValue({ rows: { sprints: 2 }, blockers: [] })
    const remove = vi.spyOn(api, 'deleteCompany').mockResolvedValue({ company_id: 1, company_name: 'Example company', rows: {} })
    vi.spyOn(api, 'me').mockResolvedValue({ user_id: 7, email: 'owner@example.test', full_name: 'Owner', memberships: remaining })
    return remove
  }

  async function typeTheNameAndDelete() {
    open('/settings/danger')
    expect(await screen.findByRole('heading', { level: 1, name: 'Danger zone' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Delete company/ }))
    expect(await screen.findByRole('list', { name: 'Rows that will be deleted' })).toHaveTextContent('sprints')
    const confirm = screen.getByRole('button', { name: 'Delete permanently' })
    const typed = screen.getByLabelText('Type Example company to confirm')
    fireEvent.change(typed, { target: { value: 'Example' } })
    expect(confirm).toBeDisabled()
    fireEvent.change(typed, { target: { value: 'Example company' } })
    expect(confirm).toBeEnabled()
    fireEvent.click(confirm)
  }

  it('deletes the company only once its name is typed back', async () => {
    authenticate()
    const others: CompanyMembership[] = [{ company_id: 2, human_role: 'Manager' }, { company_id: 3, human_role: 'Viewer' }]
    useAuthStore.setState({ memberships: [{ company_id: 1, human_role: 'Owner' }, ...others] })
    const remove = deleteCompanyLeaving(others)
    await typeTheNameAndDelete()
    await waitFor(() => expect(remove).toHaveBeenCalledWith(1, 'Example company'))
    // The selector renders only once the guard has let the refreshed account through.
    expect(await screen.findByRole('heading', { name: 'Select a company' })).toBeInTheDocument()
    expect(useAuthStore.getState().memberships).toEqual(others)
    expect(window.location.pathname).toBe('/companies/select')
    expect(useAppStore.getState().companyId).toBeNull()
  })

  it('sends the Owner of no company left to create one', async () => {
    authenticate()
    const remove = deleteCompanyLeaving([])
    await typeTheNameAndDelete()
    await waitFor(() => expect(remove).toHaveBeenCalledWith(1, 'Example company'))
    await waitFor(() => expect(window.location.pathname).toBe('/companies/new'))
    expect(useAppStore.getState().companyId).toBeNull()
  })

  it('keeps the delete closed to anyone but an Owner', async () => {
    authenticate()
    useAuthStore.setState({ memberships: [{ company_id: 1, human_role: 'Manager' }] })
    open('/settings/danger')
    expect(await screen.findByRole('button', { name: /Delete company/ })).toBeDisabled()
    expect(screen.getByText('Only an Owner can rename or delete the company.')).toBeInTheDocument()
  })
})
