import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SprintCostPanel } from './SprintCostPanel'
import { api, type SprintSummary } from '../services/api'
import { costApi, type SprintCost } from '../services/cost'
import { queryClient } from '../lib/queryClient'

const cost: SprintCost = {
  sprint_id: 7, turns: 3, reported_turns: 3, estimated_turns: 0, unavailable_turns: 0, reported_tokens: 4000,
  input_tokens: 3000, output_tokens: 1000, estimated_tokens: 0, cost_cents: null, reason: 'price_unknown',
  unpriced_models: ['mystery'], models: ['mystery'], price_source: 'models.dev',
}

describe('SprintCostPanel', () => {
  beforeEach(() => queryClient.clear())
  afterEach(() => {
    vi.restoreAllMocks()
    queryClient.clear()
  })

  it('reads nothing until opened, then shows what the Sprints list no longer repeats', async () => {
    const read = vi.spyOn(costApi, 'sprint').mockResolvedValue(cost)
    vi.spyOn(api, 'listSprints').mockResolvedValue([
      { id: 7, rework: 5, standard_findings: { deliveries: 4, findings: 2, per_delivery: 0.5 } } as SprintSummary,
    ])
    render(<QueryClientProvider client={queryClient}><SprintCostPanel sprintId={7} companyId={42} /></QueryClientProvider>)
    expect(read).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText('price unknown')).toBeInTheDocument()
    expect(screen.getByText('3.0k in · 1.0k out tokens')).toBeInTheDocument()
    expect(await screen.findByText('5 rework requests')).toBeInTheDocument()
    expect(screen.getByText(/2 standard findings in 4 deliveries/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show prompt weight' })).toBeInTheDocument()
  })
})
