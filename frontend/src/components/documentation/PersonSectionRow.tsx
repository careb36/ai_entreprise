/**
 * One person section: its heading and what to write, the current statement as
 * a claim, its history on request, and for an Owner or a Manager (`canWrite`,
 * the role the backend requires for PUT and DELETE) a form to write it and a
 * way to withdraw it. A Viewer is shown neither: the backend refuses them
 * anyway, the UI only reflects it.
 */
import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { History, PencilLine, Undo2 } from 'lucide-react'
import { useMergedBody, useSharedEdit } from '../../hooks/useSharedEdit'
import type { EditConflict, ReadAgain } from '../../lib/sharedEdit'
import { errorDetail } from '../../services/api'
import { type PersonSection, useWithdrawPersonSection, useWritePersonSection } from '../../services/documentation'
import { EditConflictNotice } from '../EditConflictNotice'
import { PersonSectionHistory } from './PersonSectionHistory'
import { StatementClaim } from './StatementClaim'
import { Spinner } from '../ui'

/** The i18n key of a section (`charter.budget` -> `charter_budget`: i18next splits keys on dots). */
export const sectionKey = (key: string) => key.replace(/\./g, '_')

interface SectionText { text: string }
const toText = (section: PersonSection): SectionText => ({ text: section.statement?.text ?? '' })
const asWritten = (body: SectionText) => body

function SectionForm({ section, name, textLimit, initial, conflict, error, saving, onSave, onCancel }: {
  section: string
  name: string
  textLimit: number
  initial: SectionText
  conflict: EditConflict<SectionText> | null
  error: string | null
  saving: boolean
  onSave: (text: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const { body, setBody, met, takeTheirs } = useMergedBody<SectionText>(initial, conflict, asWritten)
  const empty = body.text.trim().length === 0

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!empty) onSave(body.text)
  }

  return (
    <form className="space-y-2" onSubmit={submit}>
      <EditConflictNotice met={met} onTakeTheirs={takeTheirs} labels={{ text: name }} />
      <label className="block">
        <span className="sr-only">{t('documentation.personSections.textLabel', { section: name })}</span>
        <textarea value={body.text} onChange={e => setBody({ text: e.target.value })} maxLength={textLimit} rows={4}
          className="input w-full text-base" aria-describedby={`${section}-limit`} />
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" className="btn btn-primary btn-sm" disabled={empty || saving}>
          {saving && <Spinner />}{t('documentation.personSections.save')}
        </button>
        <button type="button" className="btn-tool" onClick={onCancel}>{t('documentation.personSections.cancel')}</button>
        <span id={`${section}-limit`} className="text-meta tabular-nums">
          {t('documentation.personSections.characters', { count: body.text.length, limit: textLimit })}
        </span>
      </div>
      <p className="text-xs text-fg-muted">{t('documentation.personSections.claimNote')}</p>
      {error && <p role="alert" className="text-sm text-danger">{t('documentation.personSections.saveError', { message: error })}</p>}
    </form>
  )
}

export function PersonSectionRow({ companyId, section, canWrite, textLimit, readAgain }: {
  companyId: number
  section: PersonSection
  canWrite: boolean
  textLimit: number
  readAgain: ReadAgain<PersonSection>
}) {
  const { t } = useTranslation()
  const [showHistory, setShowHistory] = useState(false)
  const [saved, setSaved] = useState(false)
  const write = useWritePersonSection()
  const edit = useSharedEdit<PersonSection, SectionText>(toText, readAgain)
  const withdraw = useWithdrawPersonSection()
  const name = t(`documentation.personSections.sections.${sectionKey(section.key)}.title`, { defaultValue: section.key })
  const what = t(`documentation.personSections.sections.${sectionKey(section.key)}.what`, { defaultValue: '' })
  const statement = section.statement

  function startEditing() {
    setSaved(false)
    write.reset()
    edit.start(section)
  }

  function submit(text: string) {
    write.mutate({ companyId, section: section.key, text, madeFrom: edit.madeFrom }, {
      onSuccess: () => { edit.stop(); setSaved(true) }, onError: edit.refused,
    })
  }

  function confirmWithdraw() {
    if (!window.confirm(t('documentation.personSections.confirmWithdraw', { section: name }))) return
    setSaved(false)
    withdraw.mutate({ companyId, section: section.key, madeFrom: section.edit_tag }, { onSuccess: () => setSaved(true) })
  }

  return (
    <li className="data-row space-y-2" data-section={section.key}>
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <h4 className="text-sm font-medium text-fg">{name}</h4>
          {what && <p className="text-xs text-fg-muted">{what}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <button type="button" className={`btn-tool ${showHistory ? 'btn-tool-on' : ''}`} aria-expanded={showHistory}
            onClick={() => setShowHistory(open => !open)}>
            <History size={13} aria-hidden="true" />{t(showHistory ? 'documentation.personSections.hideHistory' : 'documentation.personSections.history')}
          </button>
          {canWrite && !edit.initial && (
            <button type="button" className="btn-tool" onClick={startEditing}>
              <PencilLine size={13} aria-hidden="true" />{t(statement ? 'documentation.personSections.edit' : 'documentation.personSections.write')}
            </button>
          )}
          {canWrite && statement && !edit.initial && (
            <button type="button" className="btn-tool" disabled={withdraw.isPending} onClick={confirmWithdraw}>
              {withdraw.isPending ? <Spinner size={13} /> : <Undo2 size={13} aria-hidden="true" />}{t('documentation.personSections.withdraw')}
            </button>
          )}
        </div>
      </div>

      {edit.initial ? (
        <SectionForm section={section.key} name={name} textLimit={textLimit} initial={edit.initial} conflict={edit.conflict}
          error={write.isError && !edit.explains(write.error) ? errorDetail(write.error) : null}
          saving={write.isPending} onSave={submit} onCancel={edit.stop} />
      ) : statement ? (
        <StatementClaim statement={statement} />
      ) : (
        <p className="text-xs text-fg-muted">{t('documentation.personSections.notFilled')}</p>
      )}

      {withdraw.isError && <p role="alert" className="text-sm text-danger">{t('documentation.personSections.withdrawError', { message: errorDetail(withdraw.error) })}</p>}
      {saved && <p role="status" className="text-xs text-warning">{t('documentation.personSections.stale')}</p>}
      {showHistory && <PersonSectionHistory companyId={companyId} section={section.key} />}
    </li>
  )
}
