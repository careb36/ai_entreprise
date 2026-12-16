import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Save, X } from 'lucide-react'
import { useWorkflowAction, type WorkflowVersion } from '../../services/workflows'
import { Button, Field, Panel, Textarea } from '../../components/ui'
import { ActionError } from './WorkflowParts'

/** What the editor writes: a first version of a new name, or the next version of one. */
export type Editing =
  | { mode: 'new'; text: string }
  | { mode: 'revise'; id: number; name: string; version: number; text: string }

/**
 * A definition as JSON, saved as a draft. The browser only checks that the
 * text is JSON; every rule is the server's validator, which answers with the
 * draft's refusals (a refused draft is stored, never activated). The backend
 * sets the version and computes the sha256.
 */
export function WorkflowEditor({ companyId, editing, onDone }: {
  companyId: number
  editing: Editing
  onDone: (saved: WorkflowVersion | null) => void
}) {
  const { t } = useTranslation()
  const [text, setText] = useState(editing.text)
  const [notJson, setNotJson] = useState(false)
  const action = useWorkflowAction(companyId)

  const save = () => {
    let definition: unknown
    try {
      definition = JSON.parse(text)
    } catch {
      setNotJson(true)
      return
    }
    setNotJson(false)
    action.mutate(
      editing.mode === 'new' ? { kind: 'draft', definition } : { kind: 'revise', id: editing.id, definition },
      { onSuccess: saved => onDone(saved) },
    )
  }

  return (
    <Panel title={editing.mode === 'new'
      ? t('workflows.editor.newTitle')
      : t('workflows.editor.reviseTitle', { name: editing.name, version: editing.version + 1 })}>
      <div className="space-y-2 p-3">
        <p className="max-w-prose text-xs text-fg-muted">{t('workflows.editor.help')}</p>
        <Field label={t('workflows.editor.label')} hint={t('workflows.editor.hint')} error={notJson ? t('workflows.editor.notJson') : undefined}>
          <Textarea rows={14} spellCheck={false} className="font-mono text-xs" value={text} onChange={e => setText(e.target.value)} />
        </Field>
        {action.isError && <ActionError error={action.error} />}
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" size="sm" icon={Save} loading={action.isPending} onClick={save}>{t('workflows.editor.save')}</Button>
          <Button size="sm" icon={X} onClick={() => onDone(null)}>{t('workflows.editor.cancel')}</Button>
        </div>
      </div>
    </Panel>
  )
}
