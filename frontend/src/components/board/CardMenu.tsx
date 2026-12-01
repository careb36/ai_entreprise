import { useTranslation } from 'react-i18next'
import { ArrowRight, MoreHorizontal } from 'lucide-react'
import { MOVE_TARGETS, type BoardStatus } from '../../lib/kanban'
import { useMenuButton } from '../shell/useMenuButton'

/**
 * A card's actions behind one small button (after Carbon's overflow menu and
 * Linear's card menu): move the task to another column. The column already
 * says the status, so the card no longer repeats it in a select; the current
 * column is not offered. The menu follows the WAI-ARIA menu button pattern.
 */
export function CardMenu({ taskId, title, status, disabled, onMove }: {
  taskId: number
  title: string
  status: BoardStatus
  disabled: boolean
  onMove: (status: BoardStatus) => void
}) {
  const { t } = useTranslation()
  const { open, close, buttonProps, menuProps } = useMenuButton(`card-menu-${taskId}`)
  const targets = MOVE_TARGETS.filter(target => target !== status)

  return (
    <div className="relative flex-shrink-0">
      <button {...buttonProps} disabled={disabled}
        aria-label={t('kanbanBoard.card.actions', { title })}
        className="focus-ring -mr-1 flex h-6 w-6 items-center justify-center rounded text-fg-subtle hover:bg-surface-hover hover:text-fg disabled:opacity-50">
        <MoreHorizontal size={14} aria-hidden="true" />
      </button>
      {open && (
        <div {...menuProps} aria-label={t('kanbanBoard.card.actions', { title })}
          className="absolute right-0 top-7 z-20 w-48 rounded-md border border-border bg-surface-raised p-1 shadow-raised">
          <p role="presentation" className="px-2.5 pb-1 pt-1 text-xs font-medium text-fg-muted">{t('kanbanBoard.card.moveTo')}</p>
          {targets.map(target => (
            <button key={target} role="menuitem" type="button" tabIndex={-1}
              className="menu-item flex items-center gap-2"
              onClick={() => { close(true); onMove(target) }}>
              <ArrowRight size={13} aria-hidden="true" className="text-fg-muted" />
              {t(`kanban.status.${target}`, target)}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
