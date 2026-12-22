import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Box, Globe, RotateCcw, TriangleAlert } from 'lucide-react'
import { useCurrentRole, useWorkspaceStatus } from '../hooks/useQueries'
import { errorDetail } from '../services/api'
import {
  ENV_NAME, HOST_NAME, SANDBOX_MODES, useResearch, useResetCache, useSandbox, useSetResearch, useSetSandbox,
  type ResearchSetting, type SandboxMode, type SandboxSetting,
} from '../services/executionSettings'
import { useAppStore } from '../store/useAppStore'
import { AcknowledgementPanel } from '../components/AcknowledgementPanel'
import { FormActions, LoadError, LoadingRows, PageHeader, Panel, SavedNote, Spinner } from '../components/ui'

/** The sandbox limits shown, in order. */
const LIMITS = ['image', 'network', 'cpus', 'memory_mb'] as const

/** One name or host per line (commas also split), trimmed, blanks and repeats dropped. */
export function splitList(text: string): string[] {
  return [...new Set(text.split(/[\n,]/).map(item => item.trim()).filter(Boolean))]
}

/**
 * Sandbox (`/settings/sandbox`, formerly half of `/company/execution`): where
 * the company's agent-written code runs. Every member sees the setting in
 * force; a Manager changes it and resets the dependency cache.
 */
export function SandboxSettings() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'
  const sandbox = useSandbox(companyId)
  // The mode chosen in the form, saved or not: the host needs an Owner's acceptance.
  const [chosen, setChosen] = useState<{ companyId: number | null; mode: SandboxMode } | null>(null)

  return (
    <div className="space-y-4">
      <PageHeader title={t('settings.sections.sandbox.label')} subtitle={t('settings.sections.sandbox.description')} />
      {sandbox.isLoading ? <LoadingRows rows={1} label={t('execution.sandbox.loading')} />
        : sandbox.isError ? <LoadError onRetry={() => sandbox.refetch()}>{errorDetail(sandbox.error)}</LoadError>
          : sandbox.data && <SandboxPanel key={JSON.stringify([sandbox.data.mode, sandbox.data.env])} setting={sandbox.data} canManage={canManage}
            onChoose={mode => setChosen({ companyId, mode })} />}
      {companyId !== null && sandbox.data && (
        <AcknowledgementPanel key={companyId} companyId={companyId} isOwner={role === 'Owner'}
          choosingHost={(chosen?.companyId === companyId ? chosen.mode : sandbox.data.effective_mode) === 'host'} />
      )}
    </div>
  )
}

/**
 * Research access (`/settings/research`): the hosts the research tools may
 * read. Every member sees them; a Manager changes them.
 */
export function ResearchSettings() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'
  const research = useResearch(companyId)

  return (
    <div className="space-y-4">
      <PageHeader title={t('settings.sections.research.label')} subtitle={t('settings.sections.research.description')} />
      {research.isLoading ? <LoadingRows rows={1} label={t('execution.research.loading')} />
        : research.isError ? <LoadError onRetry={() => research.refetch()}>{errorDetail(research.error)}</LoadError>
          : research.data && <ResearchPanel key={research.data.hosts.join(',')} setting={research.data} canManage={canManage} />}
    </div>
  )
}

function SandboxPanel({ setting, canManage, onChoose }: {
  setting: SandboxSetting
  canManage: boolean
  onChoose: (mode: SandboxMode) => void
}) {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const save = useSetSandbox(companyId)
  const reset = useResetCache(companyId)
  const ids = { mode: useId(), env: useId(), hint: useId() }
  const [mode, setMode] = useState<SandboxMode | ''>(setting.mode ?? '')
  const [envText, setEnvText] = useState(setting.env.join('\n'))
  const [confirmReset, setConfirmReset] = useState(false)
  const names = splitList(envText)
  const invalid = names.filter(name => !ENV_NAME.test(name))
  // What the daemon's operator allows on their computer; unknown from an older daemon.
  const daemon = useWorkspaceStatus().data
  const hostMode = daemon?.host_mode
  const allowedNames = daemon?.sandbox_variables?.allowed
  const notPassed = allowedNames ? setting.env.filter(name => !allowedNames.includes(name)) : []

  return (
    <Panel title={<span className="flex items-center gap-1.5"><Box size={13} aria-hidden="true" className="text-fg-muted" />{t('execution.sandbox.title')}</span>}>
      <div className="space-y-3 p-3">
        <p className="text-xs text-fg">
          {t('execution.sandbox.inForce', { mode: t(`execution.sandbox.modes.${setting.effective_mode}`) })}
          {' '}{setting.mode === null && t('execution.sandbox.fromDeployment')}
        </p>
        {setting.effective_mode === 'host' && (
          <p role="note" className="flex items-start gap-1.5 text-xs text-warning">
            <TriangleAlert size={13} aria-hidden="true" className="mt-px flex-shrink-0" />{t('execution.sandbox.hostWarning')}
          </p>
        )}
        {hostMode?.allowed === false && (
          <p role="note" className="text-xs text-fg-muted">
            {hostMode.required
              ? t('execution.sandbox.hostRaised', { mode: t(`execution.sandbox.modes.${hostMode.required}`) })
              : t('execution.sandbox.hostUnavailable')}
          </p>
        )}
        {notPassed.length > 0 && (
          <p role="note" className="text-xs text-warning">{t('execution.sandbox.envNotPassed', { names: notPassed.join(', ') })}</p>
        )}
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-4">
          {LIMITS.map(key => (
            <div key={key}>
              <dt className="text-meta">{t(`execution.sandbox.limits.${key}`)}</dt>
              <dd className="break-all tabular-nums text-fg">{setting.limits[key] === null || setting.limits[key] === undefined ? '—' : String(setting.limits[key])}</dd>
            </div>
          ))}
        </dl>
        {canManage ? (
          <form className="space-y-3" aria-label={t('execution.sandbox.title')}
            onSubmit={event => { event.preventDefault(); if (invalid.length === 0) save.mutate({ mode: mode || null, env: names }) }}>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor={ids.mode} className="input-label">{t('execution.sandbox.mode')}</label>
                <select id={ids.mode} value={mode}
                  onChange={event => {
                    const next = event.target.value as SandboxMode | ''
                    setMode(next)
                    onChoose(next || setting.default_mode)
                  }}
                  className="select w-full">
                  <option value="">{t('execution.sandbox.default', { mode: t(`execution.sandbox.modes.${setting.default_mode}`) })}</option>
                  {SANDBOX_MODES.map(value => (
                    <option key={value} value={value} disabled={value === 'host' && hostMode?.allowed === false && setting.mode !== 'host'}>
                      {t(`execution.sandbox.modes.${value}`)}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor={ids.env} className="input-label">{t('execution.sandbox.env')}</label>
                <textarea id={ids.env} rows={3} value={envText} spellCheck={false} onChange={event => setEnvText(event.target.value)}
                  aria-invalid={invalid.length > 0} aria-describedby={ids.hint} className="input w-full font-mono text-xs" />
                <p id={ids.hint} className={`text-meta ${invalid.length > 0 ? 'text-danger' : ''}`}>
                  {invalid.length > 0 ? t('execution.sandbox.envInvalid', { names: invalid.join(', ') }) : t('execution.sandbox.envHint')}
                </p>
              </div>
            </div>
            <FormActions>
              <button type="submit" className="btn-tool border border-surface-700" disabled={save.isPending || invalid.length > 0}>
                {save.isPending && <Spinner size={13} />}{t('common.save')}
              </button>
              {save.isSuccess && <SavedNote>{t('execution.saved')}</SavedNote>}
              {save.isError && <span role="alert" className="text-xs text-danger">{errorDetail(save.error)}</span>}
            </FormActions>
          </form>
        ) : (
          <p className="text-xs text-fg-muted">
            {setting.env.length > 0 ? t('execution.sandbox.envList', { names: setting.env.join(', ') }) : t('execution.sandbox.envNone')}
            {' '}{t('execution.managersChange')}
          </p>
        )}
        {canManage && (
          <div className="space-y-2 border-t border-surface-700 pt-3">
            <p className="text-xs text-fg-muted">{t('execution.cache.hint')}</p>
            {confirmReset ? (
              <span role="group" aria-label={t('execution.cache.confirmLabel')} className="inline-flex flex-wrap items-center gap-1">
                <span className="text-xs text-warning">{t('execution.cache.confirm')}</span>
                <button type="button" className="btn-tool border border-warning/40 text-warning" disabled={reset.isPending}
                  onClick={() => reset.mutate(undefined, { onSettled: () => setConfirmReset(false) })}>
                  {reset.isPending && <Spinner size={13} />}{t('execution.cache.resetConfirm')}
                </button>
                <button type="button" className="btn-tool" onClick={() => setConfirmReset(false)}>{t('common.cancel')}</button>
              </span>
            ) : (
              <button type="button" className="btn-tool border border-surface-700" onClick={() => setConfirmReset(true)}>
                <RotateCcw size={13} aria-hidden="true" />{t('execution.cache.reset')}
              </button>
            )}
            {reset.isSuccess && (
              <SavedNote>{reset.data.quarantine_cleared ? t('execution.cache.doneQuarantine') : t('execution.cache.done')}</SavedNote>
            )}
            {reset.isError && <p role="alert" className="text-xs text-danger">{errorDetail(reset.error)}</p>}
          </div>
        )}
      </div>
    </Panel>
  )
}

function ResearchPanel({ setting, canManage }: { setting: ResearchSetting; canManage: boolean }) {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const save = useSetResearch(companyId)
  const ids = { hosts: useId(), hint: useId() }
  const [text, setText] = useState(setting.hosts.join('\n'))
  const hosts = splitList(text.toLowerCase())
  const invalid = hosts.filter(host => !HOST_NAME.test(host))

  return (
    <Panel title={<span className="flex items-center gap-1.5"><Globe size={13} aria-hidden="true" className="text-fg-muted" />{t('execution.research.title')}</span>}>
      <div className="space-y-3 p-3">
        <p className="text-xs text-fg">
          {setting.enabled ? t('execution.research.on', { roles: setting.roles.join(', ') || '—' }) : t('execution.research.off')}
        </p>
        <div>
          <p className="text-meta">{t('execution.research.defaults')}</p>
          <ul className="mt-1 flex flex-wrap gap-1" aria-label={t('execution.research.defaults')}>
            {setting.default_hosts.map(host => <li key={host}><code className="chip font-mono">{host}</code></li>)}
          </ul>
        </div>
        {canManage ? (
          <form className="space-y-3" aria-label={t('execution.research.title')}
            onSubmit={event => { event.preventDefault(); if (invalid.length === 0) save.mutate(hosts) }}>
            <div>
              <label htmlFor={ids.hosts} className="input-label">{t('execution.research.own')}</label>
              <textarea id={ids.hosts} rows={3} value={text} spellCheck={false} onChange={event => setText(event.target.value)}
                aria-invalid={invalid.length > 0} aria-describedby={ids.hint} className="input w-full font-mono text-xs" />
              <p id={ids.hint} className={`text-meta ${invalid.length > 0 ? 'text-danger' : ''}`}>
                {invalid.length > 0 ? t('execution.research.invalid', { hosts: invalid.join(', ') }) : t('execution.research.hint')}
              </p>
            </div>
            <FormActions>
              <button type="submit" className="btn-tool border border-surface-700" disabled={save.isPending || invalid.length > 0}>
                {save.isPending && <Spinner size={13} />}{t('common.save')}
              </button>
              {save.isSuccess && <SavedNote>{t('execution.saved')}</SavedNote>}
              {save.isError && <span role="alert" className="text-xs text-danger">{errorDetail(save.error)}</span>}
            </FormActions>
          </form>
        ) : (
          <p className="text-xs text-fg-muted">
            {setting.hosts.length > 0 ? t('execution.research.ownList', { hosts: setting.hosts.join(', ') }) : t('execution.research.ownNone')}
            {' '}{t('execution.managersChange')}
          </p>
        )}
      </div>
    </Panel>
  )
}
