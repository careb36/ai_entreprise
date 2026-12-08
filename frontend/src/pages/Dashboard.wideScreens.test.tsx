/**
 * REQ-3 (issue #780): the dashboard grows with the screen.
 *
 * - REQ-3.1: the KPI strip's 2xl column count equals its number of KPIs, and the
 *   main grid goes from lg:grid-cols-3 to 2xl:grid-cols-4.
 * - REQ-3.2: the dashboard's root uses page-container and adds no max-w-* of
 *   its own, leaving the width to the shared rule in styles/index.css.
 *
 * The two containers are located by data-testid so the layout assertions do
 * not depend on which element happens to sit first in the tree.
 */

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useSprintBoard, useAnalyticsSummary, useQuotas, useInbox, useSprints } from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { useAgentStore } from '../store/agentStore'
import Dashboard, { KPI_COUNT } from './Dashboard'

vi.mock('../hooks/useQueries', () => ({
  useAnalyticsSummary: vi.fn(),
  useCapabilities: vi.fn(() => ({ data: undefined, isError: false, isPending: false })),
  useInitCompany: vi.fn(() => ({ isPending: false, error: null, reset: vi.fn(), mutateAsync: vi.fn() })),
  usePlanSelfImprovementSprint: vi.fn(() => ({ isPending: false, error: null, reset: vi.fn(), mutateAsync: vi.fn() })),
  usePlanSprint: vi.fn(() => ({ isPending: false, error: null, reset: vi.fn(), mutateAsync: vi.fn() })),
  useSprintBoard: vi.fn(),
  useStartSprint: vi.fn(() => ({ isPending: false, error: null, reset: vi.fn(), mutateAsync: vi.fn() })),
  useInbox: vi.fn(),
  useQuotas: vi.fn(() => ({ data: [] })),
  useSprints: vi.fn(),
}))
vi.mock('../services/specifications', () => ({ useSpecifications: vi.fn(() => ({ data: undefined })) }))

/** True when one of the element's class tokens is exactly `name` (breaks on whitespace). */
function hasClass(element: HTMLElement, name: string): boolean {
  return element.className.split(/\s+/).includes(name)
}

/** The 2xl:grid-cols-* token of an element, or null when it has none. */
function twoXlGridCols(element: HTMLElement): string | null {
  return element.className.split(/\s+/).find(token => token.startsWith('2xl:grid-cols-')) ?? null
}

function renderDashboard() {
  return render(
    <MemoryRouter>
      <Dashboard sprintId={null} />
    </MemoryRouter>,
  )
}

describe('Dashboard wide screens (REQ-3)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useAppStore.setState({ companyId: 42, companyName: 'Acme', activeSprintId: null })
    useAgentStore.setState({ agentStates: {}, isConnected: false, connect: vi.fn(), disconnect: vi.fn() })
    vi.mocked(useSprintBoard).mockReturnValue({ data: undefined, isLoading: false } as never)
    vi.mocked(useAnalyticsSummary).mockReturnValue({ data: undefined } as never)
    vi.mocked(useQuotas).mockReturnValue({ data: [] } as never)
    vi.mocked(useInbox).mockReturnValue({ data: { blocked_tasks: [], proposals: [], pending_runs: 0, total: 0 } } as never)
    vi.mocked(useSprints).mockReturnValue({ data: [] } as never)
  })

  it('REQ-3.1 the KPI strip puts every KPI in one row from 2xl', () => {
    // The 2xl column count equals the number of KPIs the strip renders.
    renderDashboard()
    const strip = screen.getByTestId('kpi-strip')
    expect(twoXlGridCols(strip)).toBe(`2xl:grid-cols-${KPI_COUNT}`)
    // The KPI count is the real number of cards, not a copy that can drift.
    expect(strip.children).toHaveLength(KPI_COUNT)
  })

  it('REQ-3.1 the main grid goes from three columns at lg to four at 2xl', () => {
    renderDashboard()
    const grid = screen.getByTestId('main-grid')
    expect(hasClass(grid, 'lg:grid-cols-3')).toBe(true)
    expect(hasClass(grid, '2xl:grid-cols-4')).toBe(true)
  })

  it('REQ-3.1 the four 2xl columns are all filled', () => {
    // The sprint card spans two columns; the side column spans the other two
    // and puts the roster and the system panel side by side, so no column of
    // the 2xl grid stays empty.
    renderDashboard()
    const grid = screen.getByTestId('main-grid')
    const side = screen.getByTestId('side-column')
    expect(side.parentElement).toBe(grid)
    expect(hasClass(side, '2xl:col-span-2')).toBe(true)
    expect(hasClass(side, '2xl:grid-cols-2')).toBe(true)
    const spans = Array.from(grid.children).map(child => {
      const token = (child as HTMLElement).className.split(/\s+/).find(t => t.startsWith('2xl:col-span-'))
        ?? (child as HTMLElement).className.split(/\s+/).find(t => t.startsWith('lg:col-span-'))
      return token ? Number(token.split('-').pop()) : 1
    })
    expect(spans.reduce((sum, span) => sum + span, 0)).toBe(4)
  })

  it('REQ-3.2 the dashboard uses page-container and sets no width of its own', () => {
    // REQ-3.2: the dashboard's page container uses page-container (the named
    // width for lists and dashboards, REQ-1). It must not add its own max-w-*,
    // leaving the cap to the shared rule in styles/index.css.
    renderDashboard()
    const root = screen.getByTestId('dashboard')
    expect(hasClass(root, 'page-container')).toBe(true)
    expect(root.className).not.toMatch(/max-w-/)
  })
})
