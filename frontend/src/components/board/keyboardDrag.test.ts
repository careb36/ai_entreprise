import { describe, expect, it } from 'vitest'
import { boardKeyboardCoordinates, keyboardLane } from './keyboardDrag'

// Three columns: a wide one, the 44px strip of a column without tasks, a wide one.
const rect = (left: number, width: number) => ({ left, width, right: left + width, top: 100, bottom: 500, height: 400 })
const rects = new Map([['todo', rect(0, 300)], ['in_progress', rect(308, 44)], ['done', rect(360, 300)]])
const containers = [...rects.keys(), 7].map(id => ({ id }))
const card = (left: number) => ({ left, width: 256, right: left + 256, top: 120, bottom: 200, height: 80 })

function press(code: string, left: number) {
  const event = new KeyboardEvent('keydown', { code })
  return boardKeyboardCoordinates(event, {
    active: 7, currentCoordinates: { x: left, y: 120 },
    context: { collisionRect: card(left), droppableRects: rects, droppableContainers: { getEnabled: () => containers } },
  } as never)
}

const over = (left: number, own: string, pointerCoordinates: unknown = null) =>
  keyboardLane({ pointerCoordinates, collisionRect: card(left), droppableContainers: containers, droppableRects: rects } as never, own)

describe('Dragging a card with the keyboard', () => {
  it('stops at every column, the strip of an empty one included', () => {
    const strip = press('ArrowRight', 20)!
    expect(over(strip.x, 'todo')).toBe('in_progress')
    const done = press('ArrowRight', strip.x)!
    expect(over(done.x, 'todo')).toBe('done')
    expect(over(press('ArrowLeft', done.x)!.x, 'todo')).toBe('in_progress')
  })

  it('stays where it is past the last column', () => {
    expect(press('ArrowLeft', 20)).toBeUndefined()
  })

  it('names no column for a pointer, nor for the column the card is in', () => {
    expect(over(20, 'todo')).toBeNull()
    expect(over(202, 'todo', { x: 330, y: 200 })).toBeNull()
  })
})
