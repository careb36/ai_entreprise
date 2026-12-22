import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { FolderOpen } from 'lucide-react'
import { Disclosure, Spinner } from '../../components/ui'
import { FolderPicker } from '../../components/FolderPicker'
import { WorkspaceDaemonHelp } from '../../components/WorkspaceDaemonHelp'
import { DaemonStatusLine } from './DaemonStatusLine'
import { ProjectCard } from './ProjectCard'
import type { ProjectFolder } from './useProjectFolder'

/**
 * A folder on the daemon's computer: typed or picked, then checked by the
 * daemon. The wizard's first step and Settings > Project folder share it.
 */
export function FolderField({ id, folder, busy, onEnter, unavailableHint }: {
  id: string
  folder: ProjectFolder
  /** A scan or a save is running: leaving the field asks nothing. */
  busy: boolean
  onEnter?: () => void
  /** Beside the start instructions, when no daemon answered. */
  unavailableHint?: ReactNode
}) {
  const { t } = useTranslation()
  const {
    projectPath, handlePathChange, inspected, inspectPath, hostPlatform, browseButtonRef, handleBrowse,
    selectDirectory, setPickerOpen, workspaceStatus, pickerOpen, workspaceHost, chooseFolder, closePicker,
    inspecting, inspectError,
  } = folder
  return (
    <>
      <div className="space-y-2">
        <label htmlFor={id} className="input-label">{t('projectFolder.label')}</label>
        <div className="flex flex-col sm:flex-row gap-2">
          <input id={id} type="text" value={projectPath}
            onChange={e => handlePathChange(e.target.value)}
            onBlur={() => {
              const typed = projectPath.trim()
              if (typed && inspected?.path !== typed && !busy) void inspectPath(typed)
            }}
            onKeyDown={e => e.key === 'Enter' && onEnter?.()}
            placeholder={t(hostPlatform === 'win32' ? 'projectFolder.placeholderWindows' : 'projectFolder.placeholderUnix')}
            spellCheck={false} autoComplete="off"
            className="input flex-1 min-w-0 font-mono text-base" />
          <button ref={browseButtonRef} type="button" onClick={handleBrowse}
            className="btn-secondary flex-shrink-0">
            <FolderOpen size={14} aria-hidden="true" />{t('companyNew.browse')}
          </button>
        </div>
        {selectDirectory && (
          <button type="button" onClick={() => setPickerOpen(true)}
            className="rounded-sm text-xs text-accent hover:text-accent hover:underline">
            {t('projectFolder.browseDaemon')}
          </button>
        )}
        <DaemonStatusLine
          host={workspaceStatus.data?.host}
          connected={workspaceStatus.data?.connected}
          state={workspaceStatus.data?.state}
          reason={workspaceStatus.data?.reason}
          isPending={workspaceStatus.isPending}
          error={workspaceStatus.error}
          fallbackPlatform={hostPlatform} />
        {workspaceStatus.data?.connected && workspaceStatus.data.project_roots && (
          workspaceStatus.data.project_roots.roots.length > 0 ? (
            <>
              <p className="break-words text-xs text-fg-muted">
                {t('projectFolder.roots', { roots: workspaceStatus.data.project_roots.roots.join(', ') })}
              </p>
              <Disclosure variant="inline" summary={t('projectFolder.rootsHelpTitle')}>
                <p className="break-words pl-6 text-xs text-fg-muted">{t('projectFolder.rootsHelp')}</p>
              </Disclosure>
            </>
          ) : (
            // Nothing can be chosen until this is done, so the help is not hidden.
            <p className="break-words text-xs text-warning">{t('projectFolder.noRoots')} {t('projectFolder.rootsHelp')}</p>
          )
        )}
      </div>

      {pickerOpen && (
        <FolderPicker
          initialPath={inspected?.exists && inspected.is_dir ? inspected.path : undefined}
          platform={workspaceHost?.platform}
          onSelect={chooseFolder}
          onClose={closePicker} />
      )}

      {inspecting && (
        <p role="status" className="flex items-center gap-2 text-xs text-fg-muted">
          <Spinner size={13} />
          {t('projectFolder.checking')}
        </p>
      )}
      {!inspecting && inspected && <ProjectCard project={inspected} />}
      {!inspecting && inspectError?.status === 503 && (
        <WorkspaceDaemonHelp platform={hostPlatform} detail={inspectError.message}>
          {unavailableHint && <p className="text-warning">{unavailableHint}</p>}
        </WorkspaceDaemonHelp>
      )}
      {!inspecting && inspectError && inspectError.status !== 503 && (
        <div role="alert" className="alert-error text-base">
          <span className="break-all">{t('projectFolder.inspectError', { message: inspectError.message })}</span>
        </div>
      )}
    </>
  )
}
