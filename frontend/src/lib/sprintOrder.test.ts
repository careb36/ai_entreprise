import { describe, expect, it } from 'vitest'
import { attentionFirst } from './sprintOrder'
import type { SprintSummary } from '../services/api'

const sprint = (id: number, status: string, over: Partial<SprintSummary> = {}) => ({ id, status, blocked: 0, ...over }) as SprintSummary

describe('attentionFirst', () => {
  it('puts running sprints first, then the ones that wait for something, newest first in each group', () => {
    const order = attentionFirst([
      sprint(9, 'completed'),
      sprint(8, 'completed', { blocked: 1 }),
      sprint(7, 'cancelled', { blocked: 3 }),
      sprint(6, 'completed', { integration_state: 'failed' }),
      sprint(5, 'paused'),
      sprint(4, 'needs_split'),
      sprint(3, 'active'),
    ])
    expect(order.map(s => s.id)).toEqual([4, 3, 8, 6, 5, 9, 7])
  })
})
