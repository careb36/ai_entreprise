import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { LayoutGrid, List, Save, type LucideIcon } from 'lucide-react'
import KanbanBoard, { type BoardExtension } from './KanbanBoard'
import { TaskFilterBuilder } from './TaskFilterBuilder'
import { TaskListView } from './TaskListView'
import { useFilteredTasks, useSaveView, useSavedViews } from '../hooks/useTaskViews'
import { errorDetail, type SavedView, type ViewAccess, type ViewLayout } from '../services/api'
import { DEFAULT_COLUMNS, filterToRows, rowToCondition, rowsToFilter, type FilterJoin, type FilterRow } from '../lib/taskFilters'
import { Button, Disclosure, Field, Input, SegmentedFilter, Select } from './ui'

const LAYOUTS: { value: ViewLayout; Icon: LucideIcon; labelKey: string }[] = [
  { value: 'board', Icon: LayoutGrid, labelKey: 'taskViews.layoutBoard' },
  { value: 'list', Icon: List, labelKey: 'taskViews.layoutList' },
]

/**
 * A sprint's tasks as the kanban or as a list, filtered on the evidence and
 * saved as views (issue #535). With no filter and the board layout it is the
 * kanban as before (moves included); otherwise the server evaluates the
 * filter from the task projections, limited to this sprint, and the tasks are
 * shown read-only. A saved view is the company's or this person's own. Its
 * controls live in the board's one toolbar: the saved view and the
 * conditions under Filters, the layout under View.
 */
export function SprintTaskViews({ sprintId, companyId }: { sprintId: number; companyId: number | null }) {
  const { t } = useTranslation()
  const [layout, setLayout] = useState<ViewLayout>('board')
  const [rows, setRows] = useState<FilterRow[]>([])
  const [join, setJoin] = useState<FilterJoin>('and')
  const [view, setView] = useState<SavedView | null>(null)
  const [name, setName] = useState('')
  const [access, setAccess] = useState<ViewAccess>('private')
  const [notice, setNotice] = useState<{ text: string; error?: boolean } | null>(null)

  const views = useSavedViews(companyId)
  const save = useSaveView(companyId ?? 0)
  // A saved filter the builder cannot show (nested groups) is sent by its id.
  const nested = view !== null && filterToRows(view.filters) === null
  const filtering = rows.length > 0 || nested
  const filter = useMemo(() => rowsToFilter(rows, join, sprintId), [rows, join, sprintId])
  const query = companyId !== null && (filtering || layout === 'list')
    ? {
        companyId,
        filter,
        viewId: nested && view ? view.id : null,
        orderBy: view?.order_by ?? null,
        groupBy: layout === 'list' ? view?.group_by ?? null : null,
        limit: 1000,
      }
    : null
  const tasks = useFilteredTasks(query)

  const reset = () => { setView(null); setRows([]) }

  const choose = (id: string) => {
    setNotice(null)
    const chosen = views.data?.views.find(v => String(v.id) === id) ?? null
    if (!chosen) {
      reset()
      return
    }
    setView(chosen)
    const loaded = filterToRows(chosen.filters)
    setRows(loaded ? loaded.rows.filter(r => r.field !== 'sprint_id') : [])
    setJoin(loaded?.join ?? 'and')
    setLayout(chosen.layout)
    setName(chosen.name)
    setAccess(chosen.access)
  }

  const saveView = () => {
    const companyFilter = rowsToFilter(rows, join)
    const data = {
      name: name.trim(),
      filters: companyFilter ?? {},
      layout,
      access,
      visible_columns: view?.visible_columns ?? [...DEFAULT_COLUMNS],
      group_by: view?.group_by ?? null,
      order_by: view?.order_by ?? null,
    }
    const editing = view && view.can_edit && view.name === data.name ? view.id : undefined
    save.mutate({ id: editing, data: nested && editing && view ? { ...data, filters: view.filters } : data }, {
      onSuccess: saved => { setView(saved); setNotice({ text: t('taskViews.saved', { name: saved.name }) }) },
      onError: error => setNotice({ text: errorDetail(error), error: true }),
    })
  }

  const canShare = views.data?.can_share ?? false

  const filters = (
    <>
      <Field inline label={t('taskViews.savedView')}>
        <Select size="sm" className="w-auto min-w-[10rem]" value={view ? String(view.id) : ''} onChange={e => choose(e.target.value)}>
          <option value="">{t('taskViews.noView')}</option>
          {(views.data?.views ?? []).map(v => (
            <option key={v.id} value={v.id} disabled={!v.valid}>
              {v.name}{v.access === 'company' ? ` · ${t('taskViews.access.company')}` : ''}{v.locked ? ` · ${t('taskViews.locked')}` : ''}
            </option>
          ))}
        </Select>
      </Field>
      {view && !view.valid && <p role="alert" className="text-xs text-danger">{t('taskViews.invalidView')}</p>}
      {nested && <p className="text-xs text-fg-muted">{t('taskViews.nestedView')}</p>}
      <TaskFilterBuilder rows={rows} join={join} onChange={(next, nextJoin) => { setRows(next); setJoin(nextJoin) }} />
      {/* Saving a view is occasional: closed until wanted. */}
      <Disclosure variant="inline" icon={Save} summary={t('taskViews.saveAs')}>
        <div className="flex flex-wrap items-end gap-3 pl-6">
          <Field label={t('taskViews.viewName')}>
            <Input size="sm" className="w-56" value={name} maxLength={120} onChange={e => setName(e.target.value)} />
          </Field>
          <Field label={t('taskViews.accessLabel')}>
            <Select size="sm" className="w-auto" value={access} onChange={e => setAccess(e.target.value as ViewAccess)}>
              <option value="private">{t('taskViews.access.private')}</option>
              <option value="company" disabled={!canShare}>{t('taskViews.access.company')}</option>
            </Select>
          </Field>
          <Button size="sm" variant="primary" icon={Save} loading={save.isPending}
            disabled={!name.trim() || companyId === null} onClick={saveView}>
            {t('taskViews.save')}
          </Button>
        </div>
      </Disclosure>
      {notice && (
        <p role={notice.error ? 'alert' : 'status'} className={`text-xs ${notice.error ? 'text-danger' : 'text-success'}`}>{notice.text}</p>
      )}
    </>
  )

  const result: BoardExtension['result'] = query ? matching => {
    if (tasks.isError) return <p role="alert" className="p-4 text-base text-danger">{errorDetail(tasks.error)}</p>
    if (!tasks.data) return <p className="p-4 text-base text-fg-subtle" role="status">{t('taskViews.loading')}</p>
    // The search, the role and the quick view narrow the server's answer as they narrow the columns.
    const shown = matching ? tasks.data.tasks.filter(task => matching.has(task.id)) : tasks.data.tasks
    return (
      <>
        {(filtering || matching) && shown.length > 0 && (
          <p className="px-4 pt-3 text-xs text-fg-muted" role="status">{t('taskViews.count', { count: shown.length })}</p>
        )}
        <TaskListView tasks={shown} columns={view?.visible_columns ?? [...DEFAULT_COLUMNS]}
          layout={layout} groupBy={layout === 'list' ? view?.group_by ?? null : null} sprintId={sprintId} />
      </>
    )
  } : undefined

  return (
    <KanbanBoard sprintId={String(sprintId)} extension={{
      filters,
      // An incomplete condition filters nothing, so it is not counted.
      filterCount: nested ? 1 : rows.filter(row => rowToCondition(row) !== null).length,
      onClearFilters: reset,
      layout: (
        <SegmentedFilter label={t('taskViews.layout')} value={layout} onChange={setLayout}
          options={LAYOUTS.map(({ value, Icon, labelKey }) => ({ value, label: t(labelKey), icon: Icon }))} />
      ),
      result,
    }} />
  )
}
