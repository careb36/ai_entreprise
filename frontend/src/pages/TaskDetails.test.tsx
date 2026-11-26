import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import TaskDetails from './TaskDetails'
import { useAgentRuns, useCapabilities, useSprintBoard } from '../hooks/useQueries'
import { ApiError } from '../services/api'
import { useTaskCost } from '../services/cost'
import { useAppStore } from '../store/useAppStore'

vi.mock('../services/cost', async importOriginal => ({
  ...(await importOriginal<typeof import('../services/cost')>()),
  useTaskCost: vi.fn(() => ({ data: undefined })),
}))
// The relations section reads its own data (components/TaskRelations.test.tsx).
vi.mock('../components/TaskRelations', () => ({ TaskRelations: () => null }))
// So do the run secrets (components/RunSecretsPanel.test.tsx).
vi.mock('../components/RunSecretsPanel', () => ({ RunSecretsPanel: () => null }))
// So does the event log (components/TaskEventLog.test.tsx).
vi.mock('../components/TaskEventLog', () => ({ TaskEventLog: () => null }))
vi.mock('../hooks/useQueries', () => ({
  useUpdateBacklogItem: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false })),
  useSprintBoard: vi.fn(),
  useAgentRuns: vi.fn(),
  useCapabilities: vi.fn(),
  // A Viewer unless a test says otherwise: no "Edit task".
  useCurrentRole: vi.fn(() => 'Viewer'),
  useAgentMessages: vi.fn(() => ({ data: { messages: [] }, isLoading: false, isError: false })),
}))
const boardQuery = vi.mocked(useSprintBoard)
const runsQuery = vi.mocked(useAgentRuns)
const capabilitiesQuery = vi.mocked(useCapabilities)

function setup(path = '/task/12') {
  return render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/task/:taskId" element={<TaskDetails />} />
    <Route path="/sprints/:sprintId/tasks/:taskId" element={<TaskDetails />} />
  </Routes></MemoryRouter>)
}

describe('task detail errors', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useAppStore.setState({ activeSprintId: 7 })
    capabilitiesQuery.mockReturnValue({ data: undefined } as never)
    boardQuery.mockReturnValue({ data: { columns: {} }, isLoading: false, isError: false } as never)
    runsQuery.mockReturnValue({ data: { agent_runs: [] }, isLoading: false, isError: false } as never)
  })

  it.each(['bad', '12x', '0', '-1', '1.5'])('rejects malformed task ID %s without loading a board', id => {
    setup(`/task/${id}`)
    expect(screen.getByRole('alert')).toHaveTextContent(`Invalid task ID: ${id}`)
    expect(boardQuery).toHaveBeenCalledWith(null)
  })

  it('names the task and the searched sprint when the loaded board has no task', () => {
    setup()
    expect(screen.getByRole('alert')).toHaveTextContent('Task #12 was not found in sprint #7')
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('rejects a malformed explicit sprint ID without loading a board', () => {
    setup('/sprints/7x/tasks/12')
    expect(screen.getByRole('alert')).toHaveTextContent('Invalid sprint ID: 7x')
    expect(boardQuery).toHaveBeenCalledWith(null)
  })

  it('still names the searched sprint after the missing selection is cleared', () => {
    boardQuery.mockReturnValue({ isError: true, error: new ApiError(404, 'missing') } as never)
    const view = setup()
    useAppStore.setState({ activeSprintId: null })
    view.rerender(<MemoryRouter initialEntries={['/task/12']}><Routes>
      <Route path="/task/:taskId" element={<TaskDetails />} />
    </Routes></MemoryRouter>)
    expect(screen.getByRole('alert')).toHaveTextContent('Sprint #7 was not found while looking for task #12')
    expect(screen.getByRole('link')).toHaveAttribute('href', '/sprints')
  })

  it('distinguishes a missing sprint from a missing task', () => {
    boardQuery.mockReturnValue({ isError: true, error: new ApiError(404, 'missing') } as never)
    setup('/sprints/9/tasks/12')
    expect(screen.getByRole('alert')).toHaveTextContent('Sprint #9 was not found while looking for task #12')
    expect(boardQuery).toHaveBeenCalledWith(9)
  })

  it('names the task and sprint on load failure and retries the board', () => {
    const refetch = vi.fn()
    boardQuery.mockReturnValue({ isError: true, error: new ApiError(503, 'failed'), refetch } as never)
    setup()
    expect(screen.getByRole('alert')).toHaveTextContent('Failed to load sprint #7 for task #12')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(refetch).toHaveBeenCalledOnce()
  })

  it('offers the sprint list when there is no selected sprint', () => {
    useAppStore.setState({ activeSprintId: null })
    setup()
    expect(screen.getByRole('alert')).toHaveTextContent('Select a sprint to look up task #12')
    expect(screen.getByRole('link')).toHaveAttribute('href', '/sprints')
  })

  it.each(['/sprints/9/tasks/12', '/task/12'])('shows the Sprints › sprint › task breadcrumb at %s', path => {
    useAppStore.setState({ activeSprintId: 9 })
    boardQuery.mockReturnValue({
      data: {
        sprint: { id: 9, sprint_name: 'Hardening' },
        columns: { done: [{
          id: 12, sprint_id: 9, title: 'Encrypt credentials', description: 'Deliverable: crypto.py',
          status: 'done', priority: 'high', assignee: 'Developer', comments: [],
          created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z',
        }] },
      },
      isLoading: false,
      isError: false,
    } as never)
    setup(path)
    const breadcrumb = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(within(breadcrumb).getAllByRole('listitem').map(item => item.textContent))
      .toEqual(['Sprints', 'Hardening', 'Encrypt credentials'])
    expect(within(breadcrumb).getByRole('link', { name: 'Sprints' })).toHaveAttribute('href', '/sprints')
    expect(within(breadcrumb).getByRole('link', { name: 'Hardening' })).toHaveAttribute('href', '/sprints/9/board')
    expect(within(breadcrumb).queryByRole('link', { name: 'Encrypt credentials' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Encrypt credentials' })).toBeInTheDocument()
    expect(screen.getByText('Deliverable: crypto.py')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Back' })).not.toBeInTheDocument()
    expect(boardQuery).toHaveBeenCalledWith(9)
  })
})

describe('carry-over lineage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useAppStore.setState({ companyId: 42, activeSprintId: 9 })
    capabilitiesQuery.mockReturnValue({ data: { memory: false } } as never)
  })

  it('links the earlier attempt and the later one', () => {
    boardQuery.mockReturnValue({
      data: {
        sprint: { id: 9, sprint_name: 'Hardening' },
        columns: { blocked: [{
          id: 12, sprint_id: 9, title: 'Encrypt credentials', description: '',
          status: 'blocked', priority: 'high', assignee: 'Developer',
          comments: [
            { author: 'System', text: 'Carried over from task 7 ("Sprint 0"), which was blocked: too short', created_at: '' },
            { author: 'System', text: 'Carried over to sprint 10 ("Sprint 2") as task 15 by ana.', created_at: '' },
          ],
          created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z',
        }] },
      },
      isLoading: false,
      isError: false,
    } as never)
    setup('/sprints/9/tasks/12')
    const lineage = screen.getByRole('navigation', { name: 'Earlier and later attempts' })
    expect(lineage).toHaveTextContent('Another attempt at a task blocked in Sprint 0: task #7')
    expect(within(lineage).getByRole('link', { name: 'task #7' })).toHaveAttribute('href', '/task/7')
    expect(lineage).toHaveTextContent('Given another attempt in Sprint 2: task #15')
    expect(within(lineage).getByRole('link', { name: 'task #15' })).toHaveAttribute('href', '/sprints/10/tasks/15')
  })

  it("shows the task's cost, or that its price is unknown", () => {
    boardQuery.mockReturnValue({
      data: {
        sprint: { id: 9, sprint_name: 'Hardening' },
        columns: { done: [{
          id: 12, sprint_id: 9, title: 'Encrypt credentials', description: '',
          status: 'done', priority: 'high', assignee: 'Developer', comments: [],
          created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z',
        }] },
      },
      isLoading: false,
      isError: false,
    } as never)
    runsQuery.mockReturnValue({ data: { agent_runs: [] }, isLoading: false, isError: false } as never)
    vi.mocked(useTaskCost).mockReturnValue({
      data: {
        task_id: 12, runs: [], turns: 1, reported_turns: 1, estimated_turns: 0, unavailable_turns: 0,
        reported_tokens: 20, input_tokens: 10, output_tokens: 10, estimated_tokens: 0,
        cost_cents: null, reason: 'price_unknown', unpriced_models: ['mystery'], models: ['mystery'], price_source: 'models.dev',
      },
    } as never)
    setup('/sprints/9/tasks/12')
    const card = screen.getByRole('region', { name: 'Cost of this task' })
    expect(card).toHaveTextContent('price unknown')
    expect(card).not.toHaveTextContent('$')
    expect(useTaskCost).toHaveBeenCalledWith(12)
  })

  it('shows nothing for an ordinary task', () => {
    boardQuery.mockReturnValue({
      data: {
        sprint: { id: 9, sprint_name: 'Hardening' },
        columns: { done: [{
          id: 12, sprint_id: 9, title: 'Encrypt credentials', description: '',
          status: 'done', priority: 'high', assignee: 'Developer', comments: [{ author: 'Dev', text: 'Done.', created_at: '' }],
          created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z',
        }] },
      },
      isLoading: false,
      isError: false,
    } as never)
    setup('/sprints/9/tasks/12')
    expect(screen.queryByRole('navigation', { name: 'Earlier and later attempts' })).not.toBeInTheDocument()
  })
})

describe('the criteria a task covers', () => {
  function board(sprint: Record<string, unknown>, covers?: string[]) {
    return {
      data: {
        sprint: { id: 9, sprint_name: 'Hardening', ...sprint },
        columns: { done: [{
          id: 12, sprint_id: 9, title: 'Cart listing', description: '', status: 'done', priority: 'high', assignee: 'Developer',
          comments: [], covers, created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z',
        }] },
      },
      isLoading: false,
      isError: false,
    }
  }

  beforeEach(() => {
    vi.clearAllMocks()
    useAppStore.setState({ companyId: 42, activeSprintId: 9 })
    capabilitiesQuery.mockReturnValue({ data: { memory: false } } as never)
    runsQuery.mockReturnValue({ data: { agent_runs: [] }, isLoading: false, isError: false } as never)
  })

  it('links each covered criterion to the specification the sprint was planned from', () => {
    boardQuery.mockReturnValue(board({ specification_id: 5 }, ['REQ-1.1', 'REQ-1.2']) as
