/**
 * REQ-3 (issue #780): the dashboard grows with the screen.
 *
 * - REQ-3.1: the main grid goes from lg:grid-cols-3 to 2xl:grid-cols-4, every
 *   column filled. The KPI strip it also named is gone: its figures repeated
 *   the progress panel's (issue #984).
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
import Dashboard from './Dashboard'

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

  it('has no KPI strip repeating the progress panel (issue #984)', () => {
    renderDashboard()
    expect(screen.queryByTestId('kpi-strip')).not.toBeInTheDocument()
  })

  it('REQ-3.1 the main grid goes from three columns at lg to four at 2xl', () => {
    renderDashboard()
    const grid = screen.getByTestId('main-grid')
    expect(hasClass(grid, 'lg:grid-cols-3')).toBe(true)
    expect(hasClass(grid, '2xl:grid-cols-4')).toBe(true)
  })

  it('REQ-3.1 the four 2xl columns are all filled', () => {
    // The side column keeps one and the main column takes the other three, so
    // no column of the 2xl grid stays empty.
    renderDashboard()
    const grid = screen.getByTestId('main-grid')
    const side = screen.getByTestId('side-column')
    expect(side.parentElement).toBe(grid)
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
