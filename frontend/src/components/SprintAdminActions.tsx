/**
 * A sprint's edit, delete and unarchive actions on the Sprints page, behind
 * one menu button at the row's end (after Carbon's overflow menu, as the
 * board's `CardMenu`).
 *
 * A Manager (or Owner) edits the name, goal and duration; only an Owner
 * deletes, and a sprint with recorded work is archived instead, its evidence
 * kept; an Owner unarchives it. A Viewer sees none of them.
 */
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ArchiveRestore, MoreHorizontal, Pencil, Trash2 } from 'lucide-react'
import { errorDetail } from '../services/api'
import {
  REMOVABLE_STATUSES,
  useRemoveSprint,
  useUnarchiveSprint,
  useUpdateSprint,
  type ManagedSprint,
} from '../services/sprintAdmin'
import { useToast } from '../store/toastStore'
import { useMenuButton } from './shell/useMenuButton'

const MAX_DURATION_DAYS = 90

function EditForm({ sprint, companyId, onDone }: { sprint: ManagedSprint; companyId: number; onDone: () => void }) {
  const { t } = useTranslation()
  const toast = useToast()
  const update = useUpdateSprint(companyId)
  const [name, setName] = useState(sprint.sprint_name)
  const [goal, setGoal] = useState(sprint.goal ?? '')
  const [duration, setDuration] = useState(sprint.duration_days ? String(sprint.duration_days) : '')
  const [error, setError] = useState<string | null>(null)
  const nameRef = useRef<HTMLInputElement>(null)
  // Opened from the row's menu, which is gone: the keyboard continues here.
  useEffect(() => nameRef.current?.focus(), [])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const days = duration.trim() === '' ? null : Number(duration)
    if (!name.trim()) {
      setError(t('sprintAdmin.nameRequired', { defaultValue: 'The sprint needs a name.' }))
      return
    }
    if (days !== null && (!Number.isInteger(days) || days < 1 || days > MAX_DURATION_DAYS)) {
      setError(t('sprintAdmin.durationRange', { defaultValue: 'Duration is a whole number of days from 1 to {{max}}.', max: MAX_DURATION_DAYS }))
      return
    }
    setError(null)
    update.mutate(
      { sprintId: sprint.id, edit: { sprint_name: name.trim(), goal: goal.trim() || null, duration_days: days } },
      {
        onSuccess: () => {
          toast.success(t('sprintAdmin.saved', { defaultValue: 'Sprint updated' }))
          onDone()
        },
        onError: err => setError(errorDetail(err)),
      },
    )
  }

  return (
    <form noValidate onSubmit={submit} aria-label={t('sprintAdmin.editTitle', { defaultValue: 'Edit sprint' })}
      className="mt-1 grid gap-2 rounded-card border border-surface-700 p-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_7rem_auto] sm:items-end">
      <label className="text-xs text-fg-muted">
        {t('sprintAdmin.name', { defaultValue: 'Name' })}
        <input ref={nameRef} className="input mt-1 w-full" value={name} maxLength={255} onChange={e => setName(e.target.value)} />
      </label>
      <label className="text-xs text-fg-muted">
        {t('sprintAdmin.goal', { defaultValue: 'Goal' })}
        <input className="input mt-1 w-full" value={goal} maxLength={2000} onChange={e => setGoal(e.target.value)} />
      </label>
      <label className="text-xs text-fg-muted">
        {t('sprintAdmin.duration', { defaultValue: 'Days' })}
        <input className="input mt-1 w-full" type="number" min={1} max={MAX_DURATION_DAYS} value={duration}
          onChange={e => setDuration(e.target.value)} />
      </label>
      <div className="flex gap-1">
        <button type="submit" className="btn btn-primary btn-sm" disabled={update.isPending}>
          {t('common.save', { defaultValue: 'Save' })}
        </button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={onDone}>
          {t('common.cancel', { defaultValue: 'Cancel' })}
        </button>
      </div>
      {error && <p role="alert" className="text-xs text-danger sm:col-span-4">{error}</p>}
    </form>
  )
}

export function SprintAdminActions({ sprint, companyId, role }: {
  sprint: ManagedSprint
  companyId: number
  role: string | null
}) {
  const { t } = useTranslation()
  const toast = useToast()
  const [editing, setEditing] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const remove = useRemoveSprint(companyId)
  const unarchive = useUnarchiveSprint(companyId)
  const { open, close, buttonProps, menuProps } = useMenuButton(`sprint-menu-${sprint.id}`)
  const isOwner = role === 'Owner'
  const canEdit = isOwner || role === 'Manager'
  const archived = Boolean(sprint.archived_at)
  // An archived sprint has one action, the Owner's.
  if (!canEdit || (archived && !isOwner)) return null

  const removable = REMOVABLE_STATUSES.includes(sprint.status)
  const onDelete = () => {
    if (!window.confirm(t('sprintAdmin.deleteConfirm', {
      defaultValue: 'Delete "{{name}}"? A sprint with recorded work is archived, not deleted: its evidence stays and an Owner can unarchive it. A sprint nothing was recorded on is deleted with its tasks.',
      name: sprint.sprint_name,
    }))) return
    setFailure(null)
    remove.mutate(sprint.id, {
      onSuccess: result => toast.success('deleted' in result
        ? t('sprintAdmin.deleted', { defaultValue: 'Sprint deleted' })
        : t('sprintAdmin.archived', { defaultValue: 'Sprint archived: it had recorded work, which stays' })),
      onError: err => setFailure(errorDetail(err)),
    })
  }
  const onUnarchive = () => {
    setFailure(null)
    unarchive.mutate(sprint.id, {
      onSuccess: () => toast.success(t('sprintAdmin.unarchived', { defaultValue: 'Sprint unarchived' })),
      onError: err => setFailure(errorDetail(err)),
    })
  }

  const choose = (action: () => void) => () => { close(true); action() }
  const menuLabel = t('sprintAdmin.actions', { name: sprint.sprint_name })
  return (
    <div className="contents">
      <div className="relative col-start-2 row-start-1 lg:col-start-auto lg:row-start-auto">
        <button {...buttonProps} aria-label={menuLabel}
          className="focus-ring flex h-7 w-7 items-center justify-center rounded text-fg-muted hover:bg-surface-hover hover:text-fg">
          <MoreHorizontal size={16} aria-hidden="true" />
        </button>
        {open && (
          <div {...menuProps} aria-label={menuLabel}
            className="absolute right-0 top-8 z-20 w-52 rounded-md border border-border bg-surface-raised p-1 shadow-raised">
            {!archived && (
              <button role="menuitem" type="button" tabIndex={-1} className="menu-item flex items-center gap-2"
                onClick={choose(() => setEditing(true))}>
                <Pencil size={13} aria-hidden="true" className="text-fg-muted" />
                {t('sprintAdmin.edit', { defaultValue: 'Edit' })}
              </button>
            )}
            {isOwner && !archived && (
              // aria-disabled, not disabled: the keyboard still reaches it and reads why.
              <button role="menuitem" type="button" tabIndex={-1} aria-disabled={!removable || remove.isPending}
                className="menu-item flex items-start gap-2 aria-disabled:cursor-not-allowed aria-disabled:text-fg-muted"
                onClick={() => { if (removable && !remove.isPending) choose(onDelete)() }}>
                <Trash2 size={13} aria-hidden="true" className={`mt-1 shrink-0 ${removable ? 'text-danger' : 'text-fg-muted'}`} />
                <span>
                  {t('sprintAdmin.delete', { defaultValue: 'Delete' })}
                  {!removable && <span className="block text-xs">{t('sprintAdmin.stopFirst', { defaultValue: 'Stop the sprint first' })}</span>}
                </span>
              </button>
            )}
            {isOwner && archived && (
              <button role="menuitem" type="button" tabIndex={-1} aria-disabled={unarchive.isPending} className="menu-item flex items-center gap-2"
                onClick={() => { if (!unarchive.isPending) choose(onUnarchive)() }}>
                <ArchiveRestore size={13} aria-hidden="true" className="text-fg-muted" />
                {t('sprintAdmin.unarchive', { defaultValue: 'Unarchive' })}
              </button>
            )}
          </div>
        )}
      </div>
      {failure && <p role="alert" className="col-span-full text-xs text-danger">{failure}</p>}
      {editing && !archived && (
        <div className="col-span-full">
          <EditForm sprint={sprint} companyId={companyId} onDone={() => { setEditing(false); buttonProps.ref.current?.focus() }} />
        </div>
      )}
    </div>
  )
}
