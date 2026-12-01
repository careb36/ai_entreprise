import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { SprintHealthChart } from './SprintHealthChart'
import { readHealth } from '../lib/sprintHealth'

describe('SprintHealthChart', () => {
  it('renders with data, the score beside its inputs', () => {
    render(<SprintHealthChart total={10} done={5} inProgress={3} blocked={2} healthScore={85} />)

    expect(screen.getByText('Sprint Health')).toBeInTheDocument()
    expect(screen.getByText('85')).toBeInTheDocument()
    expect(screen.getByText('From the board: 2 of 10 tasks blocked, 5 done. Blocked tasks lower the score by up to 40, a sprint with nothing done by 10.')).toBeInTheDocument()
  })

  it('renders without data', () => {
    render(<SprintHealthChart total={0} done={0} inProgress={0} blocked={0} healthScore={null} />)

    expect(screen.getByText('No sprint data available')).toBeInTheDocument()
  })

  it('reads a sprint with nothing blocked and work done as on track', () => {
    render(<SprintHealthChart total={10} done={8} inProgress={2} blocked={0} healthScore={90} />)

    expect(screen.getByText('90')).toHaveClass('text-success')
    expect(screen.getByText('On track: no task blocked')).toBeInTheDocument()
  })

  // The audit's case: a completed sprint, one of two tasks blocked, scores 80.
  it('never calls a sprint with blocked tasks healthy, whatever the score', () => {
    render(<SprintHealthChart total={2} done={1} inProgress={0} blocked={1} healthScore={80} />)

    expect(screen.getByText('80')).toHaveClass('text-warning')
    expect(screen.getByText('Needs attention: 1 of 2 tasks blocked')).toBeInTheDocument()
    expect(screen.queryByText(/healthy|on track/i)).not.toBeInTheDocument()
  })
})

describe('readHealth', () => {
  it.each([
    [{ total: 0, done: 0, blocked: 0 }, 'noTasks', 'neutral'],
    [{ total: 2, done: 1, blocked: 1 }, 'blocked', 'warn'],
    [{ total: 4, done: 0, blocked: 0 }, 'nothingDone', 'neutral'],
    [{ total: 4, done: 4, blocked: 0 }, 'onTrack', 'accent'],
  ] as const)('reads %o as %s', (counts, state, tone) => {
    expect(readHealth(counts)).toEqual({ state, tone })
  })
})
