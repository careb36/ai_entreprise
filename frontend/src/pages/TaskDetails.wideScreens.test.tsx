import { render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import TaskDetails from './TaskDetails'
import { useAgentRuns, useCapabilities, useSprintBoard } from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'

// The aside panels keep their own tests (components/TaskRelations.test.tsx,
// components/TaskCostCard.test.tsx, components/RunSecretsPanel.test.tsx,
// components/TaskEventLog.test.tsx); here they render small identifiable
// markers so REQ-2.1 can assert which column they land in.
vi.mock('../components/TaskRelations', () => ({ TaskRelations: () => <div data-testid="aside-relations" /> }))
vi.mock('../components/CostSummary', () => ({ TaskCostCard: () => <div data-testid="aside-cost" /> }))
vi.mock('../components/RunSecretsPanel', () => ({ RunSecretsPanel: () => <div data-testid="aside-run-secrets" /> }))
vi.mock('../components/TaskEventLog', () => ({ TaskEventLog: () => <div data-testid="aside-event-log" /> }))
// The workflow panel keeps its own tests (components/TaskWorkflow.test.tsx).
vi.mock('../components/TaskWorkflow', () => ({ TaskWorkflow: () => <div data-testid="main-workflow" /> }))
vi.mock('../services/cost', async importOriginal => ({
  ...(await importOriginal<typeof import('../services/cost')>()),
  useTaskCost: vi.fn(() => ({ data: undefined })),
}))
vi.mock('../hooks/useQueries', () => ({
  useUpdateBacklogItem: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false })),
  useSprintBoard: vi.fn(),
  useAgentRuns: vi.fn(),
  useCapabilities: vi.fn(),
  useCurrentRole: vi.fn(() => 'Viewer'),
  useAgentMessages: vi.fn(() => ({ data: { messages: [] }, isLoading: false, isError: false })),
}))

const boardQuery = vi.mocked(useSprintBoard)
const runsQuery = vi.mocked(useAgentRuns)
const capabilitiesQuery = vi.mocked(useCapabilities)

function setup() {
  return render(<MemoryRouter initialEntries={['/sprints/9/tasks/12']}><Routes>
    <Route path="/task/:taskId" element={<TaskDetails />} />
    <Route path="/sprints/:sprintId/tasks/:taskId" element={<TaskDetails />} />
  </Routes></MemoryRouter>)
}

describe('REQ-2.1: the task page puts its secondary panels beside the main column', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useAppStore.setState({ companyId: 42, activeSprintId: 9 })
    capabilitiesQuery.mockReturnValue({ data: { memory: true } } as never)
    boardQuery.mockReturnValue({
      data: {
        sprint: { id: 9, sprint_name: 'Hardening' },
        columns: { done: [{
          id: 12, sprint_id: 9, title: 'Encrypt credentials', description: 'Deliverable: crypto.py',
          status: 'done', priority: 'high', assignee: 'Developer',
          comments: [{ author: 'Dev', text: 'Done.', created_at: '2026-10-02T00:00:00Z' }],
          created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-02T00:00:00Z',
        }] },
      },
      isLoading: false,
      isError: false,
    } as never)
    runsQuery.mockReturnValue({ data: { agent_runs: [] }, isLoading: false, isError: true, error: { status: 404 } } as never)
  })

  it('keeps the aside panels together, with evidence and comments outside', () => {
    setup()

    // REQ-2.1: a complementary landmark contains relations, cost, run secrets and event log.
    const aside = screen.getByRole('complementary', { name: 'Task resources' })
    expect(within(aside).getByTestId('aside-relations')).toBeInTheDocument()
    expect(within(aside).getByTestId('aside-cost')).toBeInTheDocument()
    expect(within(aside).getByTestId('aside-run-secrets')).toBeInTheDocument()
    expect(within(aside).getByTestId('aside-event-log')).toBeInTheDocument()

    // Evidence and comments sit in the main column, outside the aside.
    const main = screen.getByTestId('task-main-column')
    const evidence = within(main).getByRole('region', { name: 'Evidence' })
    const comments = within(main).getByRole('region', { name: 'Comments' })
    expect(aside).not.toContainElement(evidence)
    expect(aside).not.toContainElement(comments)
    // Below xl the columns stack, main column first: the DOM order is the stack order.
    expect(main.nextElementSibling).toBe(aside)
    // The app shell owns the one main landmark; the page never adds a second.
    expect(screen.queryByRole('main')).not.toBeInTheDocument()
    // The workflow sits under the evidence it reads (docs/WORKFLOWS.md, slice 1).
    expect(aside).not.toContainElement(within(main).getByTestId('main-workflow'))
    // The request comes before the result, and the result before the rest.
    const request = within(main).getByRole('region', { name: 'Request' })
    expect(request).toHaveTextContent('Deliverable: crypto.py')
    expect(request.compareDocumentPosition(evidence) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(evidence.compareDocumentPosition(comments) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // One conversation: the board's comments join it instead of a Timeline that repeated it.
    expect(within(main).queryByRole('region', { name: 'Timeline' })).not.toBeInTheDocument()

    // REQ-2.1: the two-column wrapper carries an xl:grid-cols class whose
    // second track is between 20rem and 28rem (here 24rem).
    const wrapper = aside.parentElement!
    expect(wrapper.className).toMatch(/xl:grid-cols/)
    const track = wrapper.className.match(/xl:grid-cols-\[[^\]]*_(\d+)rem\]/)
    expect(track).not.toBeNull()
    const secondTrack = Number(track![1])
    expect(secondTrack).toBeGreaterThanOrEqual(20)
    expect(secondTrack).toBeLessThanOrEqual(28)
  })
})

describe('REQ-2.2: the task page keeps room for two columns', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useAppStore.setState({ companyId: 42, activeSprintId: 9 })
    capabilitiesQuery.mockReturnValue({ data: { memory: false } } as never)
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
  })

  it('uses page-container, not page-container-reading', () => {
    const view = setup()
    const page = view.container.querySelector('.page-container')
    expect(page).not.toBeNull()
    expect(page!.className).toContain('page-container')
    expect(page!.className).not.toContain('page-container-reading')
  })
})
