import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { Trash2, TriangleAlert } from 'lucide-react'
import { useCompanyDeletion, useDeleteCompany, useRenameCompany } from '../hooks/useCompanyAdmin'
import { errorDetail } from '../services/api'
import { useAppStore } from '../store/useAppStore'
import { useAuthStore } from '../store/useAuthStore'
import { Button, Card, Field, FormActions, Input, SavedNote } from './ui'

/**
 * The company's name (`routers/company_admin.py`). Any member reads it; only
 * an Owner renames it.
 */
export function CompanyNamePanel({ companyId, isOwner }: { companyId: number; isOwner: boolean }) {
  const { t } = useTranslation()
  const companyName = useAppStore(state => state.companyName) ?? ''
  const setCompany = useAppStore(state => state.setCompany)
  const loadMe = useAuthStore(state => state.loadMe)
  const [name, setName] = useState(companyName)
  const rename = useRenameCompany(companyId)
  const trimmed = name.trim()

  const saveName = () => rename.mutate(name, {
    onSuccess: data => {
      setCompany(companyId, data.company_name)
      setName(data.company_name)
      void loadMe()
    },
  })

  return (
    <Card title={t('companyAdmin.title')} description={t('settings.sections.general.nameHint')}>
      <form className="space-y-3" onSubmit={event => { event.preventDefault(); saveName() }}>
        <Field label={t('companyAdmin.name')} error={rename.isError ? errorDetail(rename.error) : undefined}>
          <Input type="text" maxLength={100} className="sm:max-w-md" value={name}
            disabled={!isOwner || rename.isPending} onChange={event => setName(event.target.value)} />
        </Field>
        <FormActions>
          <Button type="submit" variant="primary" size="sm" loading={rename.isPending}
            disabled={!isOwner || rename.isPending || !trimmed || trimmed === companyName}>
            {t('companyAdmin.rename')}
          </Button>
          {rename.isSuccess && <SavedNote>{t('companyAdmin.renamed')}</SavedNote>}
          {!isOwner && <span className="text-xs text-fg-muted">{t('companyAdmin.ownerOnly')}</span>}
        </FormActions>
      </form>
    </Card>
  )
}

/**
 * Deleting the company (`routers/company_admin.py`), alone on the Settings
 * area's danger zone. Only an Owner deletes it. Deleting lists what goes, is
 * held back while a sprint or an owner action runs, and needs the name typed
 * back: it removes every row the company holds and cannot be undone. The
 * project folder and its branches stay on the computer that holds them.
 */
export function DeleteCompanyPanel({ companyId, isOwner }: { companyId: number; isOwner: boolean }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const companyName = useAppStore(state => state.companyName) ?? ''
  const setCompany = useAppStore(state => state.setCompany)
  const loadMe = useAuthStore(state => state.loadMe)
  const [deleting, setDeleting] = useState(false)
  const [typed, setTyped] = useState('')
  const remove = useDeleteCompany(companyId)
  const preview = useCompanyDeletion(companyId, deleting && isOwner)

  const confirmDelete = () => remove.mutate(typed, {
    onSuccess: () => {
      setCompany(null, null)
      void loadMe()
      navigate('/companies/select')
    },
  })
  const rows = Object.entries(preview.data?.rows ?? {}).sort((a, b) => b[1] - a[1])
  const blockers = preview.data?.blockers ?? []

  return (
    <section aria-labelledby="delete-company-title" className="rounded-lg border border-danger/60 bg-surface">
      <div className="flex flex-col gap-3 p-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <h2 id="delete-company-title" className="flex items-center gap-1.5 text-sm font-semibold text-fg">
            <TriangleAlert size={14} aria-hidden="true" className="text-danger" />{t('companyAdmin.deleteTitle')}
          </h2>
          <p className="text-sm text-fg-muted">{t('companyAdmin.deleteHint')}</p>
          {!isOwner && <p className="text-xs text-fg-muted">{t('companyAdmin.ownerOnly')}</p>}
        </div>
        {!deleting && (
          <Button variant="danger" size="sm" icon={Trash2} className="shrink-0" disabled={!isOwner} onClick={() => setDeleting(true)}>
            {t('companyAdmin.deleteStart')}
          </Button>
        )}
      </div>
      {deleting && (
        <div className="space-y-3 border-t border-danger/40 p-4">
          {preview.isError && <div role="alert" className="alert-error text-base">{errorDetail(preview.error)}</div>}
          {rows.length > 0 && (
            <ul aria-label={t('companyAdmin.rowsLabel')} className="grid grid-cols-2 gap-x-4 text-xs text-fg-muted md:grid-cols-3">
              {rows.map(([table, n]) => (
                <li key={table} className="flex justify-between gap-2"><span className="truncate">{table}</span><span className="tabular-nums">{n}</span></li>
              ))}
            </ul>
          )}
          {blockers.map(b => (
            <p key={b} role="note" className="text-xs text-warning">{t(`companyAdmin.blocker.${b}`, { defaultValue: b })}</p>
          ))}
          <Field label={t('companyAdmin.typeName', { name: companyName })} error={remove.isError ? errorDetail(remove.error) : undefined}>
            <Input type="text" autoComplete="off" spellCheck={false} className="sm:max-w-md" value={typed}
              onChange={event => setTyped(event.target.value)} />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button variant="danger" size="sm" loading={remove.isPending}
              disabled={remove.isPending || blockers.length > 0 || typed.trim() !== companyName}
              onClick={confirmDelete}>
              {t('companyAdmin.deleteConfirm')}
            </Button>
            <Button size="sm" onClick={() => { setDeleting(false); setTyped('') }}>
              {t('common.cancel', { defaultValue: 'Cancel' })}
            </Button>
          </div>
        </div>
      )}
    </section>
  )
}
