import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import KanbanBoard from './KanbanBoard'
import { useCurrentRole, useSprintBoard, useUpdateBacklogItem } from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'

// Custom columns (docs/WORKFLOWS.md §3.5, issue #829 slice 4): views over the
// statuses. With none the board shows its six columns as before; with one, a
// placed card sits in it, the status's own column keeps the rest, and only a
// Manager opens Board → Columns.
vi.mock('../hooks/useQueries', async importOriginal => ({
  ...(await importOriginal<typeof import('../hooks/useQueries')>()),
  useSprintBoard: vi.fn(),
  useUpdateBacklogItem: vi.fn(),
  useCurrentRole: vi.fn(),
}))

function makeItem(id: number, title: string, status: string) {
  return {
    id, sprint_id: 7, title, description: '', status, priority: 'high', assignee: 'Developer',
    comments: [], created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z',
  }
}

const shared = makeItem(3, 'Shared review', 'in_review')
const design = makeItem(4, 'Design the form', 'in_review')
const column = { id: 9, company_id: 42, status: 'in_review', label: 'Design review', position: 0 }

function stubFetch() {
  const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const body = url.pathname === '/v1/agent_runs'
      ? { agent_runs: [] }
      : url.pathname.endsWith('/board_columns')
        ? { columns: [column], statuses: [], max_columns: 24, label_limit: 60 }
        : {}
    return Promise.resolve({ ok: true, status: 200, headers: new Headers(), json: () => Promise.resolve(body) })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function board(extra: Record<string, unknown> = {}) {
  vi.mocked(useSprintBoard).mockReturnValue({
    data: { sprint: { id: 7, company_id: 42, sprint_name: 'Forms' }, columns: { in_review: [shared, design] }, total: 2, ...extra },
    isLoading: false, isError: false, refetch: vi.fn(),
  } as never)
}

function renderBoard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter><KanbanBoard sprintId="7" /></MemoryRouter>
    </QueryClientProvider>,
  )
}

function columnOf(heading: string) {
  return screen.getByRole('heading', { level: 3, name: heading }).closest('section') as HTMLElement
}

describe('Custom board columns', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useAppStore.setState({ companyId: 42 })
    vi.mocked(useUpdateBacklogItem).mockReturnValue({ mutate: vi.fn(), isPending: false } as never)
    vi.mocked(useCurrentRole).mockReturnValue('Manager')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows the six status columns when the company has none', () => {
    stubFetch()
    board()
    renderBoard()
    expect(screen.queryByRole('heading', { level: 3, name: 'Design review' })).not.toBeInTheDocument()
    expect(within(columnOf('In Review')).getByText('Shared review')).toBeInTheDocument()
    expect(within(columnOf('In Review')).getByText('Design the form')).toBeInTheDocument()
  })

  it('puts a placed card in its custom column, after its status column', () => {
    stubFetch()
    board({ board_columns: [column], placements: { '4': 9 } })
    renderBoard()
    const headings = screen.getAllByRole('heading', { level: 3 }).map(h => h.textContent)
    expect(headings.indexOf('Design review')).toBe(headings.indexOf('In Review') + 1)
    expect(within(columnOf('Design review')).getByText('Design the form')).toBeInTheDocument()
    expect(within(columnOf('In Review')).queryByText('Design the form')).not.toBeInTheDocument()
    expect(within(columnOf('In Review')).getByText('Shared review')).toBeInTheDocument()
  })

  it('lets a Manager add a column over a status', async () => {
    const fetchMock = stubFetch()
    board()
    renderBoard()
    fireEvent.click(screen.getByRole('button', { name: 'View' }))
    fireEvent.click(screen.getByRole('button', { name: 'Columns' }))
    const panel = screen.getByRole('region', { name: 'Custom columns' })
    await within(panel).findByRole('textbox', { name: 'Column name' })
    fireEvent.change(within(panel).getByRole('combobox', { name: 'Status' }), { target: { value: 'todo' } })
    const inputs = within(panel).getAllByRole('textbox', { name: 'Column name' })
    fireEvent.change(inputs[inputs.length - 1], { target: { value: 'Ready' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'Add column' }))
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith('/v1/companies/42/board_columns') && init?.method === 'POST')
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({ status: 'todo', label: 'Ready' })
    })
  })

  it('offers a Viewer no Columns button', () => {
    stubFetch()
    vi.mocked(useCurrentRole).mockReturnValue('Viewer')
    board()
    renderBoard()
    fireEvent.click(screen.getByRole('button', { name: 'View' }))
    expect(screen.getByRole('button', { name: 'Compact cards' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Columns' })).not.toBeInTheDocument()
  })
})
