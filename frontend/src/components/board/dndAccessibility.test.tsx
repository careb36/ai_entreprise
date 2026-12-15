import { renderHook } from '@testing-library/react'
import i18n from 'i18next'
import { afterEach, describe, expect, it } from 'vitest'
import type { Active, Over } from '@dnd-kit/core'
import type { BacklogItem } from '../../services/api'
import es from '../../i18n/es.json'
import { useBoardDndAccessibility } from './dndAccessibility'

const item = (id: number, title: string, status: BacklogItem['status']) => ({
  id, sprint_id: 7, title, status, priority: 'high', comments: [], created_at: '', updated_at: '',
}) as BacklogItem
const columns = { todo: [item(2, 'Encrypt credentials', 'todo')], done: [item(3, 'Write the docs', 'done')] }
const active = { id: 2 } as Active
const over = (id: string | number) => ({ id }) as Over

describe('what a screen reader hears while a card is dragged (WCAG 2.2 SC 3.1.2, 4.1.3)', () => {
  afterEach(async () => { await i18n.changeLanguage('en') })

  it('names the task and the column instead of ids', () => {
    const { result } = renderHook(() => useBoardDndAccessibility(columns))
    const { announcements, screenReaderInstructions } = result.current
    expect(screenReaderInstructions.draggable).toMatch(/^To pick up a task, press Space/)
    expect(announcements.onDragStart({ active })).toBe('Picked up task #2, Encrypt credentials.')
    expect(announcements.onDragOver({ active, over: over('done') })).toBe('Over the Done column: task #2, Encrypt credentials.')
    // Over another card: the card's column.
    expect(announcements.onDragOver({ active, over: over(3) })).toBe('Over the Done column: task #2, Encrypt credentials.')
    expect(announcements.onDragOver({ active, over: null })).toBe('Not over a column: task #2, Encrypt credentials.')
    expect(announcements.onDragEnd({ active, over: over('done') })).toBe('Dropped task #2, Encrypt credentials on the Done column.')
    expect(announcements.onDragEnd({ active, over: null })).toMatch(/outside the columns; it stays where it was/)
    expect(announcements.onDragCancel({ active, over: null })).toMatch(/^Moving task #2, Encrypt credentials was cancelled/)
  })

  it('speaks the interface language, not dnd-kit\'s built-in English', async () => {
    i18n.addResourceBundle('es', 'translation', es)
    await i18n.changeLanguage('es')
    const { result } = renderHook(() => useBoardDndAccessibility(columns))
    expect(result.current.screenReaderInstructions.draggable).toMatch(/^Para tomar una tarea/)
    expect(result.current.announcements.onDragStart({ active })).toBe('Tomaste la tarea #2, Encrypt credentials.')
  })
})
