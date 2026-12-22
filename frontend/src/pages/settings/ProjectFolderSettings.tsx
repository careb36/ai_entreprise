import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { Folder, RefreshCw, TriangleAlert } from 'lucide-react'
import { errorDetail } from '../../services/api'
import {
  isFolderHeld, useCompanyFolder, useSetCompanyFolder, type FolderSprint, type ProjectFolderState,
} from '../../services/projectFolder'
import { Button, Checkbox, FormActions, LoadError, LoadingRows, Panel, SavedNote } from '../../components/ui'
import { FolderField } from '../companyNew/FolderField'
import { ProjectCard } from '../companyNew/ProjectCard'
import { useProjectFolder } from '../companyNew/useProjectFolder'
import { SettingsPage, useSettingsContext } from './SettingsPage'

/**
 * Project folder (`/settings/folder`, issue #966): where the company's agents
 * read and write. Every member sees the folder and the daemon's check of it;
 * a Manager changes it, once the daemon has seen the new one.
 */
export function ProjectFolderSettings() {
  const { t } = useTranslation()
  const { canManage } = useSettingsContext()
  return (
    <SettingsPage title={t('settings.sections.folder.label')} description={t('settings.sections.folder.description')}>
      {companyId => <FolderPanels key={companyId} companyId={companyId} canManage={canManage} />}
    </SettingsPage>
  )
}

function FolderPanels({ companyId, canManage }: { companyId: number; canManage: boolean }) {
  const { t } = useTranslation()
  const folder = useCompanyFolder(companyId)
  if (folder.isLoading) return <LoadingRows rows={1} label={t('folderSettings.loading')} />
  if (folder.isError) return <LoadError onRetry={() => folder.refetch()}>{errorDetail(folder.error)}</LoadError>
  if (!folder.data) return null
  return (
    <>
      <Panel title={<span className="flex items-center gap-1.5"><Folder size={13} aria-hidden="true" className="text-fg-muted" />{t('folderSettings.current')}</span>}
        actions={folder.data.path && (
          <Button size="sm" variant="ghost" icon={RefreshCw} loading={folder.isFetching} onClick={() => folder.refetch()}>
            {t('folderSettings.checkAgain')}
          </Button>
        )}>
        <div className="space-y-2 p-3"><CurrentFolder state={folder.data} /></div>
      </Panel>
      {canManage
        ? <ChangeFolder companyId={companyId} state={folder.data} />
        : <p className="text-xs text-fg-muted">{t('execution.managersChange')}</p>}
    </>
  )
}

/** The recorded folder with what the daemon sees there now, or why nobody could check it. */
function CurrentFolder({ state }: { state: ProjectFolderState }) {
  const { t } = useTranslation()
  if (!state.path) {
    return (
      <p className="flex items-start gap-1.5 text-sm text-warning">
        <TriangleAlert size={14} aria-hidden="true" className="mt-0.5 flex-shrink-0" />{t('folderSettings.none')}
      </p>
    )
  }
  if (state.check?.project) return <ProjectCard project={state.check.project} />
  return (
    <>
      <p className="break-all font-mono text-sm text-fg">{state.path}</p>
      <p className="break-words text-xs text-warning">
        {t(state.check?.state === 'refused' ? 'folderSettings.refused' : 'folderSettings.unchecked', { reason: state.check?.reason ?? '' })}
      </p>
    </>
  )
}

function SprintLinks({ sprints }: { sprints: FolderSprint[] }) {
  return (
    <ul className="list-inside list-disc text-xs">
      {sprints.map(sprint => (
        <li key={sprint.id}><Link to={`/sprints/${sprint.id}/board`} className="text-accent underline">{sprint.name}</Link></li>
      ))}
    </ul>
  )
}

function ChangeFolder({ companyId, state }: { companyId: number; state: ProjectFolderState }) {
  const { t } = useTranslation()
  const folder = useProjectFolder()
  const save = useSetCompanyFolder(companyId)
  const [leave, setLeave] = useState(false)
  const { projectPath, inspected, inspecting, folderMissing } = folder
  // A change the backend held back reads the work again, so both say the same.
  const { running, open_work: openWork } = state
  const checked = inspected !== null && !folderMissing
  const ready = checked && !inspecting && running.length === 0 && (openWork.length === 0 || leave)

  return (
    <Panel title={t(state.path ? 'folderSettings.change' : 'folderSettings.set')}>
      <form className="space-y-3 p-3" aria-label={t(state.path ? 'folderSettings.change' : 'folderSettings.set')}
        onSubmit={event => {
          event.preventDefault()
          if (!ready || save.isPending) return
          save.mutate({ path: projectPath.trim(), leave_open_work: leave }, {
            onSuccess: () => { folder.handlePathChange(''); setLeave(false) },
          })
        }}>
        <FolderField id="company-folder" folder={folder} busy={save.isPending} />
        {state.path && <p className="text-xs text-fg-muted">{t('folderSettings.effects')}</p>}
        {running.length > 0 && (
          <div role="note" className="space-y-1 rounded-md border border-warning/40 bg-warning-subtle p-2.5 text-xs text-fg">
            <p>{t('folderSettings.running')}</p><SprintLinks sprints={running} />
          </div>
        )}
        {running.length === 0 && openWork.length > 0 && (
          <div role="note" className="space-y-2 rounded-md border border-warning/40 bg-warning-subtle p-2.5 text-xs text-fg">
            <p>{t('folderSettings.openWork')}</p><SprintLinks sprints={openWork} />
            <Checkbox label={t('folderSettings.leave')} checked={leave} onChange={event => setLeave(event.target.checked)} />
          </div>
        )}
        <FormActions>
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!ready || save.isPending}>
            {t('folderSettings.save')}
          </Button>
          {!checked && <span className="text-xs text-fg-muted">{t('folderSettings.checkFirst')}</span>}
          {save.isSuccess && (
            <SavedNote>{t(save.data.changed ? 'folderSettings.saved' : 'folderSettings.same')}</SavedNote>
          )}
          {save.isError && !isFolderHeld(save.error) && <span role="alert" className="text-xs text-danger">{errorDetail(save.error)}</span>}
        </FormActions>
      </form>
    </Panel>
  )
}
