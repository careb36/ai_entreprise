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
    expect(screen.queryByRole('button', { name:
