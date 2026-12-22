import { beforeEach, describe, expect, it, vi } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import App from '../App'
import { api, ApiError, type Inbox, type SprintSummary } from '../services/api'
import { useAppStore } from '../store/useAppStore'
import { authenticate, installAppTestHooks, render } from '../test/appFixtures'

installAppTestHooks()

const sprint = (over: Partial<SprintSummary>): SprintSummary => ({
  id: 1, sprint_name: 'Login', status: 'active', goal: null, start_date: null, scope_size: 'M', total: 4, done: 1, blocked: 0, rework: 0,
  second_attempts: { total: 0, done: 0, briefed: 0, briefed_done: 0 },
  architect_advice: { advised: { total: 0, done: 0, rework: 0 }, unadvised: { total: 0, done: 0, rework: 0 } }, ...over,
})
const task = (id: number, over: Partial<Inbox['blocked_tasks'][number]> = {}): Inbox['blocked_tasks'][number] => ({
  id, title: `Task ${id}`, assignee: 'Developer', sprint_id: 9, sprint_name: 'Login', sprint_status: 'active', reason: 'x', triage: null,
  frozen: false, updated_at: null, ...over,
})
const inbox = (over: Partial<Inbox>): Inbox => ({ blocked_tasks: [], proposals: [], pending_runs: 0, total: 0, ...over })
const panel = (name: string) => screen.findByRole('region', { name })
const hrefs = (element: HTMLElement) => within(element).getAllByRole('link').map(link => link.getAttribute('href'))

beforeEach(() => { authenticate() })

describe('Home', () => {
  it('is what / shows, with no redirect', async () => {
    render(<App />)
    expect(await screen.findByRole('heading', { level: 1, name: 'Home' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/')
  })

  it('lists what needs the person, each with the way to it', async () => {
    vi.mocked(api.listSprints).mockResolvedValue([sprint({})])
    vi.mocked(api.getInbox).mockResolvedValue(inbox({
      blocked_tasks: [task(1, { risk_hold: true }), task(2)], pending_runs: 2, intake_pending: 1, total: 5,
    }))
    render(<App />)
    const attention = await panel('Needs your attention')
    expect(await within(attention).findByRole('link', { name: /Task 1.*High risk, approved by QA/ })).toHaveAttribute('href', '/sprints/9/tasks/1')
    expect(within(attention).getByRole('link', { name: /Task 2.*Blocked/ })).toBeInTheDocument()
    expect(within(attention).getByRole('link', { name: '2 runs awaiting a decision' })).toBeInTheDocument()
    expect(within(attention).getByRole('link', { name: '1 new request to decide' })).toBeInTheDocument()
    expect(screen.getByText('5 things need your decision.')).toBeInTheDocument()
  })

  it('names five blocked tasks and counts the rest', async () => {
    vi.mocked(api.listSprints).mockResolvedValue([sprint({})])
    vi.mocked(api.getInbox).mockResolvedValue(inbox({ blocked_tasks: [1, 2, 3, 4, 5, 6, 7].map(id => task(id)), total: 7 }))
    render(<App />)
    const attention = await panel('Needs your attention')
    expect(await within(attention).findByRole('link', { name: '2 more blocked tasks' })).toHaveAttribute('href', '/governance')
    expect(within(attention).queryByText('Task 6')).not.toBeInTheDocument()
  })

  it('says nothing waits only when the server said so', async () => {
    vi.mocked(api.listSprints).mockResolvedValue([sprint({})])
    vi.mocked(api.getInbox).mockRejectedValue(new ApiError(403, 'not yours'))
    render(<App />)
    const attention = await panel('Needs your attention')
    expect(await within(attention).findByRole('alert')).toHaveTextContent('not yours')
    expect(screen.queryByText(/Nothing/)).not.toBeInTheDocument()
  })

  it('keeps an open sprint apart from a finished one, a failed integration among the open', async () => {
    vi.mocked(api.listSprints).mockResolvedValue([
      sprint({ id: 1, sprint_name: 'Running' }), sprint({ id: 2, sprint_name: 'Finished', status: 'completed' }),
      sprint({ id: 3, sprint_name: 'Not merged', status: 'completed', integration_state: 'failed' }),
    ])
    render(<App />)
    expect(hrefs(await panel('Open sprints'))).toEqual(['/sprints/1', '/sprints/3'])
    expect(hrefs(await panel('Finished sprints'))).toEqual(['/sprints', '/sprints/2'])
  })

  it.each([['absent', true], ['unknown', false]] as const)('with the daemon %s and a sprint open, warns: %s', async (state, warns) => {
    vi.mocked(api.listSprints).mockResolvedValue([sprint({})])
    vi.mocked(api.workspaceStatus).mockResolvedValue({ connected: false, state, host: null })
    render(<App />)
    await panel('Open sprints')
    await waitFor(() => expect(Boolean(screen.queryByText('The computer with your project is not connected'))).toBe(warns))
  })

  it.each([[true, 1], [false, 0]])('leads a company with no sprint to its first one (computer connected: %s)', async (connected, ticks) => {
    vi.mocked(api.workspaceStatus).mockResolvedValue({ connected, host: null })
    render(<App />)
    const steps = await panel('Get to your first sprint')
    expect(hrefs(steps)).toEqual(['/settings/folder', '/settings/providers', '/sprints#plan-sprint'])
    await waitFor(() => expect(within(steps).queryAllByRole('img', { name: 'Done' })).toHaveLength(ticks))
    expect(screen.queryByRole('region', { name: 'Open sprints' })).not.toBeInTheDocument()
  })

  it('asks for a company when none is selected', async () => {
    useAppStore.setState({ companyId: null, companyName: null })
    render(<App />)
    await waitFor(() => expect(screen.getByRole('heading', { level: 1, name: 'Home' })).toBeInTheDocument())
  })
})
