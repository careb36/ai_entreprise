// The command palette (issue #793, phase 3): ⌘K / Ctrl+K from anywhere, pages,
// sprints and tasks by name or #number, the ARIA combobox and listbox, and
// focus going back where it was.
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import App from '../../App'
import { api } from '../../services/api'
import { authenticate, installAppTestHooks, render } from '../../test/appFixtures'
import { matches } from './CommandPalette'

installAppTestHooks()

const sprints = [
  { id: 3, sprint_name: 'Hardening', status: 'active', goal: null, start_date: null, scope_size: 'M', total: 2, done: 1, blocked: 0 },
  { id: 4, sprint_name: 'Billing', status: 'completed', goal: null, start_date: null, scope_size: 'S', total: 1, done: 1, blocked: 0 },
]
const tasks = {
  count: 2,
  tasks: [
    { id: 12, sprint_id: 3, title: 'Encrypt credentials', status: 'todo' },
    { id: 21, sprint_id: 4, title: 'Invoice export', status: 'done' },
  ],
}

function openPalette(key: 'ctrlKey' | 'metaKey' = 'ctrlKey') {
  fireEvent.keyDown(window, { key: 'k', [key]: true })
  return screen.getByRole('combobox', { name: 'Search pages, sprints and tasks' })
}

function setUp() {
  authenticate()
  vi.mocked(api.listSprints).mockResolvedValue(sprints as never)
  const filter = vi.spyOn(api, 'filterTasks').mockResolvedValue(tasks as never)
  window.history.replaceState(null, '', '/evidence')
  render(<App />)
  return filter
}

describe('command palette', () => {
  it('opens on Ctrl+K as a modal combobox over a listbox', async () => {
    const filter = setUp()
    expect(filter).not.toHaveBeenCalled()
    const input = openPalette()
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toHaveAttribute('aria-modal', 'true')
    expect(input).toHaveFocus()
    expect(input).toHaveAttribute('aria-expanded', 'true')
    const listbox = screen.getByRole('listbox', { name: 'Results' })
    expect(input).toHaveAttribute('aria-controls', listbox.id)
    expect(within(listbox).getByRole('group', { name: 'Pages' })).toBeInTheDocument()
    expect(await within(listbox).findByRole('group', { name: 'Sprints' })).toHaveTextContent('Hardening')
    // Tasks are searched only once something is typed.
    expect(filter).not.toHaveBeenCalled()
    const first = within(listbox).getAllByRole('option')[0]
    expect(first).toHaveAttribute('aria-selected', 'true')
    expect(input).toHaveAttribute('aria-activedescendant', first.id)
  })

  it('jumps to a page with the keyboard only', async () => {
    setUp()
    const input = openPalette('metaKey')
    fireEvent.change(input, { target: { value: 'audit' } })
    const options = screen.getAllByRole('option')
    expect(options.map(option => option.textContent)).toEqual([expect.stringContaining('Audit trail'), expect.stringContaining('Audit anchors')])
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    expect(input).toHaveAttribute('aria-activedescendant', options[1].id)
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    expect(input).toHaveAttribute('aria-activedescendant', options[0].id)
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(window.location.pathname).toBe('/company/audit-trail'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('searches tasks on the server, so one past the first page is found', async () => {
    const filter = setUp()
    filter.mockResolvedValue({ count: 1, tasks: [{ id: 4321, sprint_id: 3, title: 'Rotate the signing key', status: 'todo' }] } as never)
    const input = openPalette()
    fireEvent.change(input, { target: { value: '#4321' } })
    expect(await screen.findByRole('option', { name: /Rotate the signing key/ })).toHaveTextContent('#4321 · Hardening')
    expect(filter).toHaveBeenLastCalledWith({ companyId: 1, text: '#4321', orderBy: '-id', limit: 24 })
  })

  it('finds a task by #number and a sprint by name', async () => {
    setUp()
    const input = openPalette()
    fireEvent.change(input, { target: { value: '#12' } })
    const task = await screen.findByRole('option', { name: /Encrypt credentials/ })
    expect(task).toHaveTextContent('#12 · Hardening')
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(window.location.pathname).toBe('/sprints/3/tasks/12'))

    const again = openPalette()
    fireEvent.change(again, { target: { value: 'billing' } })
    fireEvent.click(await screen.findByRole('option', { name: /Billing/ }))
    await waitFor(() => expect(window.location.pathname).toBe('/sprints/4'))
  })

  it('says when nothing matches, and closes on Escape with focus back where it was', () => {
    setUp()
    const sprintsLink = screen.getByRole('link', { name: 'Sprints' })
    sprintsLink.focus()
    const input = openPalette()
    fireEvent.change(input, { target: { value: 'zzzz' } })
    expect(within(screen.getByRole('dialog')).getByRole('status')).toHaveTextContent('Nothing matches “zzzz”.')
    expect(input).not.toHaveAttribute('aria-activedescendant')
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(sprintsLink).toHaveFocus()
  })

  it('opens from the sidebar search button too, and Ctrl+K closes it again', () => {
    setUp()
    fireEvent.click(screen.getAllByRole('button', { name: /Search or jump to/ })[0])
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it.each([
    ['', true], ['#7', true], ['7', true], ['#8', false], ['enc cred', true], ['cred enc', true], ['encrypt x', false],
  ])('matches %j: %s', (query, expected) => {
    expect(matches({ id: 7, haystack: 'encrypt credentials #7' }, query)).toBe(expected)
  })
})
