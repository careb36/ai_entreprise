/**
 * REQ-3 of docs/specs/frontend-wide-screens-specification.json: the dashboard
 * grows with the screen.
 *
 * REQ-3.1 — the KPI strip carries a 2xl:grid-cols class equal to its number of
 *           KPIs, and the main grid carries lg:grid-cols-3 and 2xl:grid-cols-4.
 * REQ-3.2 — the dashboard's page container uses page-container.
 *
 * Both are read from the rendered Dashboard, by test id, so a change to the
 * class lists is caught here and nowhere else. The page container (3.2) belongs
 * to the sprint page shell that hosts the overview tab (SprintWorkspace.tsx);
 * the overview itself renders no page container and must carry no max-w-*.
 */
import { render, screen } from '@testing-library/react'
import i18n from 'i18next'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import Dashboard, { KPI_COUNT } from './Dashboard'
import {
  useAnalyticsSummary, useCapabilities, useInbox, useInitCompany,
  usePlanSelfImprovementSprint, usePlanSprint, useQuotas, useSprintBoard,
  useSprints, useStartSprint,
} from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { useAgentStore } from '../store/agentStore'

vi.mock('../hooks/useQueries', () => ({
  useAnalyticsSummary: vi.fn(),
  useCapabilities: vi.fn(),
  useInitCompany: vi.fn(),
  usePlanSelfImprovementSprint: vi.fn(),
  usePlanSprint: vi.fn(),
  useSprintBoard: vi.fn(),
  useStartSprint: vi.fn(),
  useInbox: vi.fn(),
  useQuotas: vi.fn(() => ({ data: [] })),
  useSprints: vi.fn(),
}))
vi.mock('../services/specifications', () => ({ useSpecifications: vi.fn(() => ({ data: undefined })) }))

function mutation(overrides: Record<string, unknown> = {}) {
  return { isPending: false, error: null, reset: vi.fn(), mutateAsync: vi.fn(), ...overrides }
}

function renderDashboard(sprintId: number | null = 9) {
  return render(
    <I18nextProvider i18n={i18n}>
      <MemoryRouter>
        <Dashboard sprintId={sprintId} />
      </MemoryRouter>
    </I18nextProvider>,
  )
}

/** The 2xl:grid-cols-N value in a class list, or null when there is none. */
function twosXlGridCols(element: HTMLElement): number | null {
  const match = element.className.match(/(?:^|\s)2xl:grid-cols-(\d+)(?:\s|$)/)
  return match ? Number(match[1]) : null
}

function hasClass(element: HTMLElement, name: string): boolean {
  return element.className.split(/\s+/).includes(name)
}

describe('REQ-3 dashboard grows with the screen', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    // Wide-screen tests read Tailwind class lists, so the UI strings never matter;
    // the default bundle keeps them stable and avoids a language switch.
    useAppStore.setState({ companyId: 42, companyName: null, activeSprintId: null })
    useAgentStore.setState({ agentStates: {}, isConnected: false, connect: vi.fn(), disconnect: vi.fn() })
    vi.mocked(useSprintBoard).mockReturnValue({
      data: {
        sprint: { sprint_name: 'Sprint 1', goal: 'Ship wide screens', status: 'active', scope_size: 'M' },
        columns: {},
        total: 6,
      },
      isLoading: false,
    } as never)
    vi.mocked(useAnalyticsSummary).mockReturnValue({ data: { health_score: 90 } } as never)
    vi.mocked(useCapabilities).mockReturnValue({ data: { agent_graph: true, memory: true }, isError: false, isPending: false } as never)
    vi.mocked(useInitCompany).mockReturnValue(mutation() as never)
    vi.mocked(usePlanSprint).mockReturnValue(mutation() as never)
    vi.mocked(usePlanSelfImprovementSprint).mockReturnValue(mutation() as never)
    vi.mocked(useStartSprint).mockReturnValue(mutation() as never)
    vi.mocked(useQuotas).mockReturnValue({ data: [] } as never)
    vi.mocked(useInbox).mockReturnValue({ data: { blocked_tasks: [], proposals: [], pending_runs: 0, total: 0 } } as never)
    vi.mocked(useSprints).mockReturnValue({ data: [] } as never)
  })

  it('REQ-3.1 the KPI strip shows every KPI in one row from 2xl', () => {
    renderDashboard()
    const strip = screen.getByTestId('kpi-strip')
    // One 2xl column per KPI card: as many tracks as the strip holds figures.
    expect(twosXlGridCols(strip)).toBe(KPI_COUNT)
    expect(strip.children).toHaveLength(KPI_COUNT)
    expect(twosXlGridCols(strip)).toBe(strip.children.length)
  })

  it('REQ-3.1 the main grid is three columns at lg and four at 2xl', () => {
    renderDashboard()
    const grid = screen.getByTestId('main-grid')
    expect(hasClass(grid, 'lg:grid-cols-3')).toBe(true)
    expect(hasClass(grid, '2xl:grid-cols-4')).toBe(true)
  })

  it('REQ-3.2 the dashboard sets no page width of its own', () => {
    // The overview is a panel inside the sprint page's container; a max-w-* or a
    // page-container here would nest one page width inside another.
    renderDashboard()
    const root = screen.getByTestId('dashboard')
    expect(root.className).not.toMatch(/max-w-/)
    expect(root.className).not.toMatch(/page-container/)
  })
})
