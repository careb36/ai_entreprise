// A refused start and a paused sprint link to the page that settles them (issue #966).
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SprintStatusBanner, StartChoice } from './SprintControls'
import { startNeeds } from './StartRefusal'
import { queryClient } from '../lib/queryClient'
import { ApiError } from '../services/api'
import { workControlApi, type SprintState } from '../services/workControl'

const sprint: SprintState = {
  id: 8, company_id: 1, sprint_name: 'S0', status: 'planned', start_date: '', scope_size: 'M', item_limit: 8,
}
const refused = (data: unknown) => new ApiError(409, 'Unexpected error (409).', 'No project folder: …', data)
const wrap = (node: React.ReactNode) =>
  render(<QueryClientProvider client={queryClient}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider>)

describe('a start that is refused', () => {
  afterEach(() => { vi.restoreAllMocks(); queryClient.clear() })

  it('reads what is missing from the 409 only', () => {
    expect(startNeeds(refused({ missing_project_folder: true, missing_acknowledgements: [{ kind: 'tests_off' }] })))
      .toEqual(['project_folder', 'acknowledgement'])
    expect(startNeeds(refused({ missing_project_folder: false, missing_acknowledgements: [] }))).toEqual([])
    expect(startNeeds(new ApiError(500, 'x', undefined, { missing_project_folder: true }))).toEqual([])
    expect(startNeeds(null)).toEqual([])
  })

  it('says why and links to each setting instead of the raw error', async () => {
    vi.spyOn(workControlApi, 'startSprint').mockRejectedValue(
      refused({ missing_project_folder: true, missing_acknowledgements: [{ kind: 'host_sandbox' }] }))
    wrap(<SprintStatusBanner sprint={sprint} />)
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The sprint did not start.')
    expect(alert).not.toHaveTextContent('409')
    expect(screen.getByRole('link', { name: 'Set the project folder' })).toHaveAttribute('href', '/settings/folder')
    expect(screen.getByRole('link', { name: 'Review it in Sandbox' })).toHaveAttribute('href', '/settings/sandbox')
  })

  it.each([
    ['project_folder', 'Set the project folder', '/settings/folder'],
    ['acknowledgement', 'Review it in Sandbox', '/settings/sandbox'],
  ] as const)('links the pause for %s to its page', (kind, name, href) => {
    wrap(<SprintStatusBanner sprint={{ ...sprint, status: 'paused', pause_kind: kind, pause_reason: 'x' }} />)
    expect(screen.getByRole('link', { name })).toHaveAttribute('href', href)
  })

  it('offers no immediate start to a company without a folder', () => {
    wrap(<StartChoice checked humanLed={false} noFolder onChange={() => {}} />)
    expect(screen.getByRole('checkbox')).toBeDisabled()
    expect(screen.getByRole('checkbox')).not.toBeChecked()
    expect(screen.getByText('Sprint 0 waits: the company has no project folder yet.')).toBeInTheDocument()
  })
})
