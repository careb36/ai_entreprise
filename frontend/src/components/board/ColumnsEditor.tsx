/**
 * Board → Columns (docs/WORKFLOWS.md §6, slice 4, issue #829): a Manager adds,
 * renames, orders and removes the company's custom columns. Each is a view
 * over exactly one of the six statuses, fixed when it is added; a card moved
 * between columns of one status keeps its status and its work.
 *
 * Every refusal is the server's (`services/loop/board_columns.py`), shown as
 * it sent it.
 */
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, ArrowRight, Plus, Trash2, X } from 'lucide-react'
import { errorDetail } from '../../services/api'
import {
  useBoardColumnAction, useBoardColumns, type BoardColumnAction, type BoardColumnDef, type ColumnStatus,
} from '../../services/boardColumns'
import { BOARD_COLUMNS } from '../../lib/kanban'

function ColumnRow({ column, first, last, busy, onAction }: {
  column: BoardColumnDef
  first: boolean
  last: boolean
  busy: boolean
  onAction: (action: BoardColumnAction) => void
}) {
  const { t } = useTranslation()
  const [label, setLabel] = useState(column.label)
  const changed = label.trim() !== '' && label.trim() !== column.label
  const inputId = `board-column-label-${column.id}`
  return (
    <li className="flex flex-wrap items-center gap-1.5">
      <label htmlFor={inputId} className="sr-only">{t('boardColumns.label')}</label>
      <input id={inputId} value={label} onChange={e => setLabel(e.target.value)} maxLength={120}
        className="input control-sm min-w-0 flex-1" />
      <button type="button" className="btn-ghost btn-sm" disabled={!changed || busy}
        onClick={() => onAction({ kind: 'rename', id: column.id, label })}>
        {t('boardColumns.save')}
      </button>
      <button type="button" className="btn-ghost btn-sm h-8 w-8 p-0" disabled={first || busy}
        aria-label={t('boardColumns.moveLeft', { column: column.label })} title={t('boardColumns.moveLeft', { column: column.label })}
        onClick={() => onAction({ kind: 'move', id: column.id, position: column.position - 1 })}>
        <ArrowLeft size={13} aria-hidden="true" />
      </button>
      <button type="button" className="btn-ghost btn-sm h-8 w-8 p-0" disabled={last || busy}
        aria-label={t('boardColumns.moveRight', { column: column.label })} title={t('boardColumns.moveRight', { column: column.label })}
        onClick={() => onAction({ kind: 'move', id: column.id, position: column.position + 1 })}>
        <ArrowRight size={13} aria-hidden="true" />
      </button>
      <button type="button" className="btn-ghost btn-sm h-8 w-8 p-0 text-danger" disabled={busy}
        aria-label={t('boardColumns.remove', { column: column.label })} title={t('boardColumns.remove', { column: column.label })}
        onClick={() => onAction({ kind: 'remove', id: column.id })}>
        <Trash2 size={13} aria-hidden="true" />
      </button>
    </li>
  )
}

export function ColumnsEditor({ companyId, panelId, onClose }: { companyId: number | null; panelId: string; onClose: () => void }) {
  const { t } = useTranslation()
  const { data, isLoading } = useBoardColumns(companyId)
  const action = useBoardColumnAction(companyId)
  const [status, setStatus] = useState<ColumnStatus>('in_review')
  const [label, setLabel] = useState('')
  const [error, setError] = useState<string | null>(null)
  const columns = data?.columns ?? []
  const full = data ? columns.length >= data.max_columns : false

  const run = (next: BoardColumnAction, after?: () => void) => {
    setError(null)
    action.mutate(next, { onSuccess: () => after?.(), onError: failure => setError(errorDetail(failure)) })
  }
  const add = (event: FormEvent) => {
    event.preventDefault()
    run({ kind: 'add', status, label }, () => setLabel(''))
  }
  const headingId = `${panelId}-heading`

  return (
    <section id={panelId} aria-labelledby={headingId} className="panel mx-4 mt-3 space-y-3 p-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <h3 id={headingId} className="text-sm font-semibold text-fg">{t('boardColumns.title')}</h3>
          <p className="mt-0.5 text-xs text-fg-muted">{t('boardColumns.intro')}</p>
        </div>
        <button type="button" className="btn-ghost btn-sm h-8 w-8 p-0" onClick={onClose}
          aria-label={t('boardColumns.close')} title={t('boardColumns.close')}>
          <X size={14} aria-hidden="true" />
        </button>
      </div>

      {error && <p role="alert" className="rounded-lg border border-danger/40 bg-danger-subtle px-3 py-2 text-xs text-danger">{error}</p>}
      {isLoading && <p className="text-xs text-fg-subtle">{t('kanban.loading')}</p>}
      {data && columns.length === 0 && <p className="text-xs text-fg-subtle">{t('boardColumns.empty')}</p>}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {BOARD_COLUMNS.map(({ id, titleKey }) => {
          const own = columns.filter(column => column.status === id)
          if (own.length === 0) return null
          return (
            <div key={id} className="space-y-1.5">
              <h4 className="text-xs font-semibold text-fg-muted">{t('boardColumns.over', { status: t(titleKey) })}</h4>
              <ul className="space-y-1.5">
                {own.map((column, index) => (
                  <ColumnRow key={`${column.id}-${column.label}`} column={column} first={index === 0} last={index === own.length - 1}
                    busy={action.isPending} onAction={next => run(next)} />
                ))}
              </ul>
            </div>
          )
        })}
      </div>

      <form onSubmit={add} className="flex flex-wrap items-end gap-2 border-t border-surface-700 pt-3">
        <label className="flex flex-col gap-1 text-xs text-fg-muted">
          {t('boardColumns.status')}
          <select value={status} onChange={e => setStatus(e.target.value as ColumnStatus)} className="select control-sm w-auto pr-7">
            {BOARD_COLUMNS.map(({ id, titleKey }) => <option key={id} value={id}>{t(titleKey)}</option>)}
          </select>
        </label>
        <label className="flex min-w-[12rem] flex-1 flex-col gap-1 text-xs text-fg-muted">
          {t('boardColumns.label')}
          <input value={label} onChange={e => setLabel(e.target.value)} maxLength={120}
            placeholder={t('boardColumns.labelPlaceholder')} className="input control-sm" />
        </label>
        <button type="submit" className="btn-primary btn-sm gap-1" disabled={!label.trim() || full || action.isPending}>
          <Plus size={13} aria-hidden="true" />{t('boardColumns.add')}
        </button>
        {full && <p className="w-full text-xs text-fg-subtle">{t('boardColumns.full', { count: data?.max_columns })}</p>}
      </form>
    </section>
  )
}
