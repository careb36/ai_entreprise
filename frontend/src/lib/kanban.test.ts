import { describe, expect, it } from 'vitest'
import type { BacklogItem, ObservedFacts } from '../services/api'
import {
  BOARD_COLUMNS, EMPTY_FILTERS, adjacentStatus, boardLanes, dropAction, filterColumns, filtersActive, latestMessages, matchesFilters, needsPerson,
  relativeTime, roleInitials, roleTone, rolesOf,
} from './kanban'

const NOTHING: ObservedFacts = { run_id: null, verdict: null, risk_tier: null, risk_areas: [], protected_paths: [], waits_for_person: false }

function item(id: number, extra: Partial<BacklogItem> = {}): BacklogItem {
  return {
    id, sprint_id: 7, title: `Task ${id}`, status: 'todo', priority: 'medium', assignee: 'Developer',
    comments: [], created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', ...extra,
  }
}

describe('the board helpers', () => {
  it('moves one column at a time and stops at the edges', () => {
    expect(adjacentStatus('todo', 1)).toBe('in_progress')
    expect(adjacentStatus('in_review', -1)).toBe('in_progress')
    // Discarded is a column, never a move: a task is discarded from its page.
    expect(adjacentStatus('blocked', 1)).toBeNull()
    expect(adjacentStatus('discarded', -1)).toBeNull()
    expect(adjacentStatus('todo', -1)).toBeNull()
    expect(adjacentStatus('blocked', 1)).toBeNull()
  })

  it('reads "needs a person" only from what was observed', () => {
    expect(needsPerson(item(1))).toBe(false)
    expect(needsPerson(item(1, { observed: NOTHING }))).toBe(false)
    expect(needsPerson(item(1, { observed: { ...NOTHING, waits_for_person: true } }))).toBe(true)
    // A protected path a person already accepted: the matches stay, the hold does not.
    expect(needsPerson(item(1, { status: 'done', observed: { ...NOTHING, protected_paths: ['bench/x.json'] } }))).toBe(false)
    expect(needsPerson(item(1, { observed: { ...NOTHING, protected_paths: ['bench/x.json'], waits_for_person: true } }))).toBe(true)
    // An agent saying a person must look is a message, not an observation.
    expect(needsPerson(item(1, { comments: [{ author: 'Developer', text: 'a person must review', created_at: '' }] }))).toBe(false)
  })

  it('filters by text, number, role and preset', () => {
    const risky = item(2, { title: 'Encrypt tokens', assignee: 'SecOps', observed: { ...NOTHING, risk_tier: 'high' } })
    const waiting = item(3, { title: 'Checkout', waiting_for: [2] })
    expect(filtersActive(EMPTY_FILTERS)).toBe(false)
    expect(matchesFilters(risky, { ...EMPTY_FILTERS, search: 'encrypt' })).toBe(true)
    expect(matchesFilters(risky, { ...EMPTY_FILTERS, search: '#2' })).toBe(true)
    expect(matchesFilters(waiting, { ...EMPTY_FILTERS, search: 'encrypt' })).toBe(false)
    expect(matchesFilters(risky, { ...EMPTY_FILTERS, role: 'SecOps' })).toBe(true)
    expect(matchesFilters(waiting, { ...EMPTY_FILTERS, role: 'SecOps' })).toBe(false)
    expect(matchesFilters(risky, { ...EMPTY_FILTERS, preset: 'highRisk' })).toBe(true)
    expect(matchesFilters(waiting, { ...EMPTY_FILTERS, preset: 'highRisk' })).toBe(false)
    expect(matchesFilters(waiting, { ...EMPTY_FILTERS, preset: 'waiting' })).toBe(true)

    const columns = { todo: [risky, waiting], done: [] }
    expect(filterColumns(columns, EMPTY_FILTERS)).toBe(columns)
    expect(filterColumns(columns, { ...EMPTY_FILTERS, preset: 'waiting' })).toEqual({ todo: [waiting], done: [] })
    expect(rolesOf(columns)).toEqual(['Developer', 'SecOps'])
  })

  it('lists the latest messages first, at most the limit', () => {
    const a = item(1, { comments: [{ author: 'QA', text: 'old', created_at: '2026-10-01T00:00:00Z' }] })
    const b = item(2, { comments: [{ author: 'System', text: 'new', created_at: '2026-10-02T00:00:00Z' }] })
    expect(latestMessages({ todo: [a], blocked: [b] }).map(m => m.text)).toEqual(['new', 'old'])
    expect(latestMessages({ todo: [a], blocked: [b] }, 1)).toHaveLength(1)
  })

  it('orders ISO and naive UTC timestamps by time, not by their text', () => {
    // Text order puts "2026-10-02T08..." after "2026-10-02 09..." (the space sorts first).
    const agent = item(1, { comments: [{ author: 'QA', text: 'older', created_at: '2026-10-02T08:00:00Z' }] })
    const person = item(2, { comments: [{ author: 'Owner', text: 'newer', created_at: '2026-10-02 09:00:00' }] })
    const offset = item(3, { comments: [{ author: 'System', text: 'oldest', created_at: '2026-10-02T09:30:00+02:00' }] })
    expect(latestMessages({ todo: [agent, offset], blocked: [person] }).map(m => m.text)).toEqual(['newer', 'older', 'oldest'])
    expect(latestMessages({ todo: [agent, offset], blocked: [person] }, 1).map(m => m.text)).toEqual(['newer'])
  })

  it('gives a role two letters and always the same tone', () => {
    expect(roleInitials('BackendDeveloper')).toBe('BD')
    expect(roleInitials('QA')).toBe('QA')
    expect(roleInitials('Developer')).toBe('DE')
    expect(roleTone('QA')).toBe(roleTone('QA'))
  })

  it('says how long ago, reading the backend naive UTC timestamps', () => {
    const now = Date.parse('2026-10-01T12:00:00Z')
    expect(relativeTime('2026-10-01 11:48:00', 'en', now)).toBe('12 min. ago')
    expect(relativeTime('2026-10-01T09:00:00Z', 'en', now)).toBe('3 hr. ago')
    expect(relativeTime('not a date', 'en', now)).toBeNull()
    expect(relativeTime(undefined, 'en', now)).toBeNull()
  })
})

describe('custom columns (issue #829, slice 4)', () => {
  it('leaves the board as it is with no custom column', () => {
    const columns = { todo: [item(1)], done: [item(2, { status: 'done' })] }
    const { lanes, items } = boardLanes({ columns })
    expect(items).toBe(columns)
    expect(lanes.map(lane => lane.key)).toEqual(BOARD_COLUMNS.map(column => column.id))
    expect(lanes.every(lane => lane.columnId === null)).toBe(true)
  })

  it('puts each custom column after its status and a placed card in it', () => {
    const review = [item(3, { status: 'in_review' }), item(4, { status: 'in_review' })]
    const { lanes, items } = boardLanes({
      columns: { todo: [item(1)], in_review: review },
      board_columns: [{ id: 9, company_id: 1, status: 'in_review', label: 'Design review', position: 0 }],
      placements: { '4': 9 },
    })
    expect(lanes.map(lane => lane.key)).toEqual(['todo', 'in_progress', 'in_review', 'column-9', 'done', 'blocked', 'discarded'])
    expect(lanes[3]).toMatchObject({ status: 'in_review', columnId: 9, label: 'Design review' })
    expect(items.in_review.map(card => card.id)).toEqual([3])
    expect(items['column-9'].map(card => card.id)).toEqual([4])
    expect(items.todo.map(card => card.id)).toEqual([1])
  })

  it('places a card within its status and moves its status otherwise', () => {
    const card = item(4, { status: 'in_review' })
    const own = { key: 'in_review', status: 'in_review' as const, columnId: null, titleKey: 'kanban.review' }
    const design = { ...own, key: 'column-9', columnId: 9, label: 'Design review' }
    const done = { key: 'done', status: 'done' as const, columnId: null, titleKey: 'kanban.done' }
    expect(dropAction(card, design, true, null)).toEqual({ kind: 'place', columnId: 9 })
    expect(dropAction(card, own, true, 9)).toEqual({ kind: 'place', columnId: null })
    expect(dropAction(card, design, true, 9)).toBeNull()
    expect(dropAction(card, done, true, 9)).toEqual({ kind: 'status', status: 'done', columnId: null })
    // With no custom column, every drop is today's status move.
    expect(dropAction(card, own, false, null)).toEqual({ kind: 'status', status: 'in_review', columnId: null })
  })
})
