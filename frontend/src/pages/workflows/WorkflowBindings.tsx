import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link2, Unlink } from 'lucide-react'
import { useBoardColumns } from '../../services/boardColumns'
import {
  POINT_LIFECYCLE, useBindingAction, type BindingPoint, type WorkflowBinding, type WorkflowVersion,
} from '../../services/workflows'
import { Badge, Button, CountPill, Panel } from '../../components/ui'
import { ActionError } from './WorkflowParts'

const OWN = 'own'
const POINTS: BindingPoint[] = ['todo', 'done', 'sprint_close']

/** Where a binding applies: a To do column, the Done status's own column, or the sprint's close. */
function placeOf(binding: WorkflowBinding, own: string, t: (key: string) => string): string {
  if (binding.point === 'done') return t('workflows.bindings.point.done')
  if (binding.point === 'sprint_close') return t('workflows.bindings.point.sprint_close')
  return binding.column_label ?? own
}

/**
 * Bindings (docs/WORKFLOWS.md §3.5, slices 5 and 8; issue #829): which work workflow a To do column runs, for one
 * task kind or any; which after-done workflow runs when a task closes done; and which sprint workflow runs at the
 * sprint's close. A card is resolved from the column it was claimed from, most specific binding first, then an
 * unbound active version by its kind, then the built-in; after done and at the close only a binding puts one in
 * force. Only a signed-in Owner binds or unbinds; the backend refuses everyone else, and every refusal shown here
 * is the server's.
 */
export function WorkflowBindings({ companyId, bindings, versions, owner }: {
  companyId: number
  bindings: WorkflowBinding[]
  versions: WorkflowVersion[]
  owner: boolean
}) {
  const { t } = useTranslation()
  const action = useBindingAction(companyId)
  const columns = useBoardColumns(companyId).data?.columns.filter(c => c.status === 'todo') ?? []
  const [point, setPoint] = useState<BindingPoint>('todo')
  const names = [...new Set(versions
    .filter(v => v.lifecycle === POINT_LIFECYCLE[point] && (v.status === 'active' || v.status === 'draft'))
    .map(v => v.name))]
  const [name, setName] = useState('')
  const [column, setColumn] = useState(OWN)
  const [kind, setKind] = useState('')
  const chosen = names.includes(name) ? name : names[0] || ''

  const bind = (event: FormEvent) => {
    event.preventDefault()
    if (!chosen) return
    action.mutate({
      kind: 'bind',
      binding: {
        point,
        workflow_name: chosen,
        board_column_id: point === 'todo' && column !== OWN ? Number(column) : null,
        kind: point === 'sprint_close' ? null : kind.trim() || null,
      },
    }, { onSuccess: () => setKind('') })
  }

  return (
    <Panel title={t('workflows.bindings.title')}
      count={<CountPill count={bindings.length} label={t('workflows.bindings.countLabel', { count: bindings.length })} />}>
      <p className="max-w-prose px-3 pt-2 text-xs text-fg-muted">{t('workflows.bindings.help')}</p>
      {bindings.length === 0
        ? <p className="px-3 py-2.5 text-sm text-fg-muted">{t('workflows.bindings.none')}</p>
        : (
          <ul className="data-list">
            {bindings.map(binding => (
              <li key={binding.id} className="data-row flex flex-wrap items-center gap-2 px-3 py-2.5 text-sm">
                <span>{placeOf(binding, t('workflows.bindings.ownColumn'), t)}</span>
                <span className="text-xs text-fg-muted">
                  {binding.kind ? t('workflows.forKind', { kind: binding.kind }) : t('workflows.bindings.anyKind')}
                </span>
                <code className="chip font-mono">{binding.workflow_name}</code>
                {binding.in_force
                  ? <Badge tone="success">{t('workflows.bindings.inForce', { version: binding.active_version })}</Badge>
                  : <Badge tone="warning">{t('workflows.bindings.notInForce')}</Badge>}
                {owner && (
                  <span className="ml-auto">
                    <Button size="sm" icon={Unlink} loading={action.isPending}
                      onClick={() => action.mutate({ kind: 'unbind', id: binding.id })}>
                      {t('workflows.bindings.unbind')}
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      {action.isError && <div className="px-3 pb-2"><ActionError error={action.error} /></div>}
      {owner ? (
        <form onSubmit={bind} className="flex flex-wrap items-end gap-2 border-t border-border px-3 py-2.5">
          <label className="flex flex-col gap-1 text-xs text-fg-muted">
            {t('workflows.bindings.pointLabel')}
            <select value={point} onChange={e => setPoint(e.target.value as BindingPoint)} className="select control-sm w-auto pr-7">
              {POINTS.map(p => <option key={p} value={p}>{t(`workflows.bindings.point.${p}`)}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-fg-muted">
            {t('workflows.bindings.workflow')}
            <select value={chosen} onChange={e => setName(e.target.value)} className="select control-sm w-auto pr-7">
              {names.map(n => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          {point === 'todo' && (
            <label className="flex flex-col gap-1 text-xs text-fg-muted">
              {t('workflows.bindings.column')}
              <select value={column} onChange={e => setColumn(e.target.value)} className="select control-sm w-auto pr-7">
                <option value={OWN}>{t('workflows.bindings.ownColumn')}</option>
                {columns.map(c => <option key={c.id} value={String(c.id)}>{c.label}</option>)}
              </select>
            </label>
          )}
          {point !== 'sprint_close' && (
            <label className="flex flex-col gap-1 text-xs text-fg-muted">
              {t('workflows.bindings.kind')}
              <input value={kind} onChange={e => setKind(e.target.value)} maxLength={32}
                placeholder={t('workflows.bindings.kindPlaceholder')} className="input control-sm" />
            </label>
          )}
          <Button type="submit" size="sm" variant="primary" icon={Link2} disabled={!chosen} loading={action.isPending}>
            {t('workflows.bindings.bind')}
          </Button>
        </form>
      ) : <p className="px-3 pb-2.5 text-xs text-fg-muted">{t('workflows.bindings.ownerBinds')}</p>}
    </Panel>
  )
}
