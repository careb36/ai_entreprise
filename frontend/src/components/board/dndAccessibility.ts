import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import type { Announcements, ScreenReaderInstructions, UniqueIdentifier } from '@dnd-kit/core'
import type { BacklogItem } from '../../services/api'
import { BOARD_COLUMNS, findColumnIdByItemId, findLaneKeyByItemId } from '../../lib/kanban'

/**
 * What a screen reader hears while a card is dragged with the keyboard (Space
 * on its handle, the arrows, Space again): dnd-kit's instructions and
 * announcements, in the interface's language instead of its built-in English
 * (WCAG 2.2 SC 3.1.2, Language of Parts; SC 4.1.3, Status Messages), naming
 * the task and the column instead of raw ids.
 */
export function useBoardDndAccessibility(columns: Record<string, BacklogItem[]>, names?: Record<string, string>): {
  announcements: Announcements
  screenReaderInstructions: ScreenReaderInstructions
} {
  const { t } = useTranslation()
  return useMemo(() => {
    const titles = new Map(Object.values(columns).flat().map(item => [item.id, item.title]))
    const task = (id: UniqueIdentifier) => t('kanbanBoard.dnd.task', { id, title: titles.get(Number(id)) ?? '' })
    const column = (id: UniqueIdentifier | undefined): string | null => {
      if (id === undefined) return null
      if (names) {  // Custom columns: each lane by its own name (issue #829, slice 4).
        const key = String(id) in names ? String(id) : findLaneKeyByItemId(columns, Number(id))
        return key ? names[key] ?? null : null
      }
      const columnId = BOARD_COLUMNS.find(entry => entry.id === String(id))?.id ?? findColumnIdByItemId(columns, Number(id))
      const entry = BOARD_COLUMNS.find(candidate => candidate.id === columnId)
      return entry ? t(entry.titleKey) : null
    }
    return {
      screenReaderInstructions: { draggable: t('kanbanBoard.dnd.instructions') },
      announcements: {
        onDragStart: ({ active }) => t('kanbanBoard.dnd.pickedUp', { task: task(active.id) }),
        onDragOver: ({ active, over }) => {
          const target = column(over?.id)
          return target
            ? t('kanbanBoard.dnd.over', { task: task(active.id), column: target })
            : t('kanbanBoard.dnd.notOver', { task: task(active.id) })
        },
        onDragEnd: ({ active, over }) => {
          const target = column(over?.id)
          return target
            ? t('kanbanBoard.dnd.dropped', { task: task(active.id), column: target })
            : t('kanbanBoard.dnd.droppedNowhere', { task: task(active.id) })
        },
        onDragCancel: ({ active }) => t('kanbanBoard.dnd.cancelled', { task: task(active.id) }),
      },
    }
  }, [columns, names, t])
}
