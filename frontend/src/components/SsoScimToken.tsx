import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Copy, KeyRound, RefreshCw, Trash2, TriangleAlert, X } from 'lucide-react'
import { useIssueScimToken, useRevokeScimToken, useScimSettings } from '../hooks/useSso'
import { ApiError, errorDetail } from '../services/api'
import { copyText, selectField } from '../lib/copyText'
import { FormActions, LoadError, LoadingRows, Panel, SavedNote, Spinner } from './ui'

/** A field the Owner copies from: read-only, selected on focus, with a copy button. */
function CopyField({ label, value }: { label: string; value: string }) {
  const { t } = useTranslation()
  const fieldId = useId()
  const [copied, setCopied] = useState<boolean | null>(null)
  return (
    <div>
      <label htmlFor={fieldId} className="input-label">{label}</label>
      <div className="flex flex-wrap gap-2">
        <input id={fieldId} readOnly value={value} autoComplete="off" spellCheck={false}
          onFocus={event => event.currentTarget.select()} className="input min-w-0 flex-1 font-mono" />
        <button type="button" className="btn-tool border border-border"
          onClick={() => { void copyText(value).then(ok => { setCopied(ok); if (!ok) selectField(fieldId) }) }}>
          <Copy size={13} aria-hidden="true" />{t('sso.scim.copy')}
        </button>
        {copied === true && <SavedNote>{t('sso.scim.copied')}</SavedNote>}
        {copied === false && <p role="alert" className="w-full text-xs text-warning">{t('common.copyFailed')}</p>}
      </div>
    </div>
  )
}

/**
 * The connection's SCIM 2.0 endpoint and bearer token (issue #717,
 * docs/design/scim.md), for an Owner: the base URL the identity provider is
 * given, the live token's dates (never its value), and issuing, rotating or
 * revoking it. A new token is shown once: it lives only in this component's
 * state, the mutation's copy is dropped at once, and dismissing it forgets it.
 */
export function SsoScimToken({ companyId }: { companyId: number | null }) {
  const { t } = useTranslation()
  const settings = useScimSettings(companyId, true)
  const issue = useIssueScimToken(companyId)
  const revoke = useRevokeScimToken(companyId)
  const [shown, setShown] = useState<string | null>(null)
  const live = settings.data?.token ?? null

  function issueToken() {
    if (live && !window.confirm(t('sso.scim.rotateConfirm'))) return
    issue.mutate(undefined, {
      onSuccess: issued => {
        setShown(issued.value)
        issue.reset() // the value stays here only, not in the mutation cache
      },
    })
  }

  function revokeToken() {
    if (!window.confirm(t('sso.scim.revokeConfirm'))) return
    setShown(null)
    revoke.mutate()
  }

  const issueError = issue.error instanceof ApiError && issue.error.status === 403
    ? t('sso.scim.ssoRequired')
    : t('sso.scim.issueError', { message: errorDetail(issue.error) })

  return (
    <div className="mt-4">
      <Panel title={t('sso.scim.title')}>
        <div className="space-y-3 p-3">
          <p className="text-xs text-fg-muted">{t('sso.scim.intro')}</p>
          {settings.isLoading ? (
            <LoadingRows rows={2} />
          ) : settings.isError ? (
            <LoadError onRetry={() => settings.refetch()}>{errorDetail(settings.error)}</LoadError>
          ) : settings.data ? (
            <>
              <CopyField label={t('sso.scim.baseUrl')} value={settings.data.base_url} />
              <dl className="grid gap-1 text-xs text-fg-muted sm:grid-cols-[9rem_1fr]">
                <dt>{t('sso.scim.token')}</dt>
                <dd className="text-fg">
                  {live
                    ? t('sso.scim.issued', {
                      when: live.created_at ? new Date(live.created_at).toLocaleString() : '—',
                      who: live.created_by ?? '—',
                    })
                    : t('sso.scim.none')}
                </dd>
                {live && (
                  <>
                    <dt>{t('sso.scim.lastUsed')}</dt>
                    <dd>{live.last_used_at ? new Date(live.last_used_at).toLocaleString() : t('sso.scim.neverUsed')}</dd>
                  </>
                )}
              </dl>
              {shown && (
                <section aria-label={t('sso.scim.newTitle')} className="panel border-warning/40 p-3">
                  <div className="flex items-start gap-2">
                    <TriangleAlert size={16} aria-hidden="true" className="mt-0.5 flex-shrink-0 text-warning" />
                    <div className="min-w-0 flex-1 space-y-2">
                      <h3 className="panel-title">{t('sso.scim.newTitle')}</h3>
                      <p className="text-xs text-fg">{t('sso.scim.shownOnce')}</p>
                      <CopyField label={t('sso.scim.secretLabel')} value={shown} />
                    </div>
                    <button type="button" className="btn-tool" onClick={() => setShown(null)} aria-label={t('sso.scim.dismiss')}>
                      <X size={14} aria-hidden="true" />
                    </button>
                  </div>
                </section>
              )}
              <FormActions>
                <button type="button" className="btn-primary" disabled={issue.isPending || revoke.isPending} onClick={issueToken}>
                  {issue.isPending
                    ? <Spinner size={13} />
                    : live ? <RefreshCw size={13} aria-hidden="true" /> : <KeyRound size={13} aria-hidden="true" />}
                  {live ? t('sso.scim.rotate') : t('sso.scim.issue')}
                </button>
                {live && (
                  <button type="button" className="btn-tool border border-border text-danger"
                    disabled={issue.isPending || revoke.isPending} onClick={revokeToken}>
                    <Trash2 size={13} aria-hidden="true" />{t('sso.scim.revoke')}
                  </button>
                )}
                {issue.isError && <span role="alert" className="text-xs text-danger">{issueError}</span>}
                {revoke.isError && (
                  <span role="alert" className="text-xs text-danger">
                    {t('sso.scim.revokeError', { message: errorDetail(revoke.error) })}
                  </span>
                )}
              </FormActions>
            </>
          ) : null}
        </div>
      </Panel>
    </div>
  )
}
