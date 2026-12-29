import { describe, expect, it } from 'vitest'
import { changedParts, mergeEdits, textLines } from './sharedEdit'

const BASE = { title: 'A', summary: 'one', requirements: [{ title: 'R', criteria: [{ then: 'x' }] }], constraints: ['c'] }

describe('mergeEdits', () => {
  it('takes the other person\'s parts this one left alone and keeps the rest', () => {
    const mine = { ...BASE, summary: 'mine' }
    const theirs = { ...BASE, title: 'Theirs', constraints: ['c', 'd'] }
    expect(mergeEdits(BASE, mine, theirs)).toEqual({
      body: { ...BASE, title: 'Theirs', summary: 'mine', constraints: ['c', 'd'] }, taken: ['title', 'constraints'], both: [],
    })
  })

  it('keeps this person\'s text of a part both changed, and names it', () => {
    const mine = { ...BASE, requirements: [{ title: 'Mine', criteria: [] }] }
    const theirs = { ...BASE, requirements: [] }
    const merged = mergeEdits<{ requirements: unknown[]; title: string }>(BASE, mine, theirs)
    expect(merged.body.requirements).toBe(mine.requirements)
    expect([merged.taken, merged.both]).toEqual([[], ['requirements']])
  })

  it('says nothing of a part both changed alike', () => {
    const same = { ...BASE, title: 'Same' }
    expect(mergeEdits(BASE, same, { ...same })).toMatchObject({ body: same, taken: [], both: [] })
  })

  it('reads a nested part as its texts', () => {
    expect(textLines(BASE.requirements)).toEqual(['R', 'x'])
    expect(textLines([])).toEqual([])
  })
})

describe('changedParts', () => {
  it('says the lines that went and came in each part that changed', () => {
    expect(changedParts(BASE, { ...BASE, title: 'B', constraints: ['c', 'd'] })).toEqual([
      { part: 'title', gone: ['A'], came: ['B'] }, { part: 'constraints', gone: [], came: ['d'] },
    ])
    expect(changedParts({ list: ['a', 'b'] }, { list: ['b', 'a'] })).toEqual([{ part: 'list', gone: [], came: [] }])
    expect(changedParts(BASE, { ...BASE })).toEqual([])
  })
})
