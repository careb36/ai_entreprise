import { fireEvent, render, screen } from '@testing-library/react'
import { Link, MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ErrorBoundary } from './ErrorBoundary'
import { ApiError } from '../services/api'

function Page() {
  const { pathname } = useLocation()
  if (pathname === '/broken') throw new ApiError(500, 'generic', 'The record is unreadable')
  return <p>{pathname}</p>
}

function Shell() {
  const { pathname } = useLocation()
  return (
    <>
      <Link to="/fine">go</Link>
      <Link to="/broken?tab=2">same</Link>
      <ErrorBoundary resetKey={pathname}><Page /></ErrorBoundary>
    </>
  )
}

describe('ErrorBoundary', () => {
  beforeEach(() => { vi.spyOn(console, 'error').mockImplementation(() => {}) })
  afterEach(() => vi.restoreAllMocks())

  it('shows the reason, and forgets it when the route changes', () => {
    render(<MemoryRouter initialEntries={['/broken']}><Shell /></MemoryRouter>)
    expect(screen.getByRole('alert')).toHaveTextContent('The record is unreadable')
    fireEvent.click(screen.getByText('same'))
    expect(screen.getByRole('alert')).toBeInTheDocument()
    fireEvent.click(screen.getByText('go'))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByText('/fine')).toBeInTheDocument()
  })
})
