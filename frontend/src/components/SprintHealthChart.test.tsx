import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { SprintHealthChart } from './SprintHealthChart'
import { readHealth } from '../lib/sprintHealth'

describe('SprintHealthChart', () => {
  it('writes each count once, and how the score is made beside it', () => {
    render(<SprintHealthChart counts={{ total: 10, done: 5, in_progress: 3, blocked: 2, todo: 0 }} healthScore={85} />)

    expect(screen.getByRole('heading', { name: 'Progress' })).toBeInTheDocument()
    expect(screen.getByText('5 of 10 tasks done')).toBeInTheDocument()
    // Only the statuses that hold tasks, and done is already in the sentence.
    expect(screen.getAllByRole('listitem').map(item => item.textContent)).toEqual(['3 in progress', '2 blocked'])
    expect(screen.getAllByText(/\b2\b/)).toHaveLength(1)
    expect(screen.getByText('Health 85/100')).toBeInTheDocument()
    expect(screen.getByText('Computed from the board: blocked tasks lower the score by up to 40 points, a sprint with nothing done by 10.')).toBeInTheDocument()
  })

  it('renders without data', () => {
    render(<SprintHealthChart counts={{ total: 0, done: 0 }} healthScore={null} />)

    expect(screen.getByText('No sprint data available')).toBeInTheDocument()
  })

  it('reads a sprint with nothing blocked and work done as on track', () => {
    render(<SprintHealthChart counts={{ total: 10, done: 8, in_progress: 2 }} healthScore={90} />)

    expect(screen.getByText('Health 90/100')).toBeInTheDocument()
    expect(screen.getByText('no task blocked')).toHaveClass('text-success')
  })

  // The audit's case: a completed sprint, one of two tasks blocked, scores 80.
  it('never calls a sprint with blocked tasks healthy, whatever the score', () => {
    render(<SprintHealthChart counts={{ total: 2, done: 1, blocked: 1 }} healthScore={80} />)

    expect(screen.getByText('Health 80/100')).toBeInTheDocument()
    expect(screen.getByText('blocked tasks need attention')).toHaveClass('text-warning')
    expect(screen.queryByText(/healthy|on track|no task blocked/i)).not.toBeInTheDocument()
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
