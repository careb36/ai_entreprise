import type { ClientRect, CollisionDetection, DroppableContainer, KeyboardCoordinateGetter, UniqueIdentifier } from '@dnd-kit/core'
import { sortableKeyboardCoordinates } from '@dnd-kit/sortable'

type Lane = { id: UniqueIdentifier; rect: ClientRect }

/** The columns, left to right: their ids are strings, a card's is its number. */
function lanesOf(containers: Iterable<DroppableContainer | undefined>, rects: Map<UniqueIdentifier, ClientRect>): Lane[] {
  const lanes: Lane[] = []
  for (const container of containers) {
    const rect = container && rects.get(container.id)
    if (container && rect && typeof container.id === 'string') lanes.push({ id: container.id, rect })
  }
  return lanes.sort((a, b) => a.rect.left - b.rect.left)
}

/** The column under the middle of the dragged card, or the nearest one between two. */
function laneAt(lanes: Lane[], card: ClientRect): number {
  const x = card.left + card.width / 2
  const distance = ({ rect }: Lane) => Math.max(rect.left - x, x - rect.right, 0)
  return lanes.reduce((best, lane, index) => (distance(lane) < distance(lanes[best]) ? index : best), 0)
}

/**
 * ← and → take a card picked up with the keyboard to the next column, one at a
 * time. dnd-kit's own rule looks for the nearest corners, so it jumped over
 * the narrow strip of a column without tasks. ↑ and ↓ keep dnd-kit's rule.
 */
export const boardKeyboardCoordinates: KeyboardCoordinateGetter = (event, args) => {
  const step = event.code === 'ArrowLeft' ? -1 : event.code === 'ArrowRight' ? 1 : 0
  const { collisionRect, droppableContainers, droppableRects } = args.context
  if (!step || !collisionRect) return sortableKeyboardCoordinates(event, args)
  event.preventDefault()
  const lanes = lanesOf(droppableContainers.getEnabled(), droppableRects)
  const next = lanes[laneAt(lanes, collisionRect) + step]
  if (!next) return undefined
  return { x: next.rect.left + next.rect.width / 2 - collisionRect.width / 2, y: Math.max(collisionRect.top, next.rect.top) }
}

/**
 * The column a keyboard drag is over: a card is wider than a strip, so the
 * largest overlap would name its neighbour. Null for a pointer, and while the
 * card is still over its own column.
 */
export function keyboardLane(args: Parameters<CollisionDetection>[0], ownLane: string | undefined): UniqueIdentifier | null {
  if (args.pointerCoordinates) return null
  const lanes = lanesOf(args.droppableContainers, args.droppableRects)
  if (lanes.length === 0) return null
  const { id } = lanes[laneAt(lanes, args.collisionRect)]
  return id === ownLane ? null : id
}
