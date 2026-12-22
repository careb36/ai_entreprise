/**
 * The dependency lock files a sprint's integrations met in conflict (issue
 * #1014), newest first. A lock file is never merged as text nor given to an
 * agent: the workspace daemon regenerates it with the project's package
 * manager in the sandbox, or leaves it to a person with the reason. All shown
 * here is what the daemon observed: the command, its exit status and the
 * file's hash before and after.
 */
import { useTranslation } from 'react-i18next'
import { CheckCircle2, Hourglass, UserCheck } from 'lucide-react'
import type { IntegrationHistoryEntry, IntegrationLockFile } from '../services/integration'
import { StatusBadge, type StatusLook, statusLook } from './ui'

const LOOKS: Record<string, StatusLook> = {
  regenerated: { icon: CheckCircle2, tone: 'success' },
  waiting: { icon: Hourglass, tone: 'warning' },
  person: { icon: UserCheck, tone: 'warning' },
}

function LockFile({ integration, file }: { integration: number; file: IntegrationLockFile }) {
  const { t } = useTranslation()
  const look = statusLook(LOOKS, file.state)
  const observed = file.observed
  return (
    <li className="space-y-1 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge icon={look.icon} tone={look.tone} label={t(`lockFiles.state.${file.state}`, { defaultValue: file.state })} />
        <code className="font-mono text-fg">{file.path}</code>
        <span className="text-fg-muted">{t('lockFiles.on', { id: integration })}</span>
        {file.branch && <code className="font-mono text-fg-muted">{file.branch}</code>}
      </div>
      {file.reason && <p className="break-words text-fg-muted">{file.reason}</p>}
      {observed && (
        <p className="break-words text-fg-muted">
          <code className="font-mono">{observed.command}</code>
          {' · '}
          {observed.exit_code == null ? t('lockFiles.noExit') : t('lockFiles.exit', { code: observed.exit_code })}
          {observed.sha256_after && (
            <> · {t('lockFiles.hashes', { before: observed.sha256_before.slice(0, 12), after: observed.sha256_after.slice(0, 12) })}</>
          )}
        </p>
      )}
    </li>
  )
}

/** Each lock file in conflict across the plan's integrations; nothing when there was none. */
export function IntegrationLockFiles({ history }: { history: IntegrationHistoryEntry[] | undefined }) {
  const { t } = useTranslation()
  const files = (history ?? []).flatMap(row => (row.lock_files ?? []).map(file => ({ id: row.id, file })))
  if (files.length === 0) return null
  return (
    <section aria-label={t('lockFiles.title')} className="space-y-2 text-xs">
      <h4 className="font-medium text-fg">{t('lockFiles.title')}</h4>
      <p className="text-meta">{t('lockFiles.note')}</p>
      <ol className="data-list rounded-md border border-surface-700">
        {files.map(({ id, file }) => <LockFile key={`${id}:${file.branch}:${file.path}`} integration={id} file={file} />)}
      </ol>
    </section>
  )
}
