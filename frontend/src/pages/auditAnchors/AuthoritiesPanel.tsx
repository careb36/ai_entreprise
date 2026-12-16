import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorDetail } from '../../services/api'
import { useSaveAnchorSettings, type AnchorSettings } from '../../services/auditAnchors'
import { useAppStore } from '../../store/useAppStore'
import { FormActions, Panel, SavedNote, Spinner } from '../../components/ui'

/**
 * Several timestamping authorities and the quorum (issue #872): each
 * authority anchors every head with its own token, and a head counts as
 * verified once the quorum of distinct authorities (a certificate, a
 * customer key) verified it. Only an Owner changes them.
 */
export default function AuthoritiesPanel({ initial, editable }: { initial: AnchorSettings; editable: boolean }) {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const save = useSaveAnchorSettings(companyId)
  const [quorum, setQuorum] = useState(initial.quorum ?? 1)
  const [url, setUrl] = useState('')
  const [pem, setPem] = useState('')
  const extra = initial.tsa_authorities ?? []

  const add = () => save.mutate({ add_tsa_authority: { url: url.trim(), cert_pem: pem } }, {
    onSuccess: () => { setUrl(''); setPem('') },
  })

  return (
    <Panel title={t('auditAnchors.authorities.title')}>
      <div className="space-y-4 p-3">
        <p className="text-xs text-fg-muted">{t('auditAnchors.authorities.help')}</p>
        <fieldset disabled={!editable} className="space-y-4">
          <ul className="data-list rounded-md border border-surface-700 text-xs">
            {initial.tsa_url && (
              <li className="flex items-center gap-2 px-3 py-2">
                <span className="min-w-0 flex-1 break-all text-fg">{initial.tsa_url}</span>
                <span className="text-meta">{t('auditAnchors.authorities.primary')}</span>
              </li>
            )}
            {extra.map(authority => (
              <li key={authority.cert_sha256} className="flex items-center gap-2 px-3 py-2">
                <span className="min-w-0 flex-1 break-all text-fg">
                  {authority.url} <code className="font-mono text-fg-muted">{authority.cert_sha256.slice(0, 16)}</code>
                </span>
                {authority.retired_at ? (
                  <span className="text-meta">{t('auditAnchors.retired')}</span>
                ) : (
                  <button type="button" className="btn-tool border border-surface-700"
                    onClick={() => save.mutate({ retire_tsa_authority: authority.cert_sha256 })}>
                    {t('auditAnchors.retire')}
                  </button>
                )}
              </li>
            ))}
            {!initial.tsa_url && extra.length === 0 && (
              <li className="px-3 py-2 text-fg-muted">{t('auditAnchors.authorities.none')}</li>
            )}
          </ul>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="input-label">{t('auditAnchors.authorities.url')}</span>
              <input className="input w-full" value={url} onChange={e => setUrl(e.target.value)} />
            </label>
            <label className="block">
              <span className="input-label">{t('auditAnchors.authorities.cert')}</span>
              <textarea className="textarea w-full font-mono text-xs" rows={2} value={pem} onChange={e => setPem(e.target.value)} />
            </label>
          </div>
          <FormActions>
            <button type="button" className="btn-tool border border-surface-700" disabled={save.isPending || !url.trim() || !pem.trim()} onClick={add}>
              {t('auditAnchors.authorities.add')}
            </button>
          </FormActions>
          <div className="flex flex-wrap items-end gap-3 border-t border-surface-700 pt-3">
            <label className="block">
              <span className="input-label">{t('auditAnchors.authorities.quorum')}</span>
              <input type="number" min={1} max={5} className="input w-24 tabular-nums" value={quorum}
                onChange={e => setQuorum(Number(e.target.value))} />
            </label>
            <button type="button" className="btn-primary btn-sm" disabled={save.isPending} onClick={() => save.mutate({ quorum })}>
              {save.isPending && <Spinner size={13} />}
              {t('auditAnchors.authorities.saveQuorum')}
            </button>
            {save.isSuccess && <SavedNote>{t('auditAnchors.saved')}</SavedNote>}
          </div>
          <p className="text-xs text-fg-muted">{t('auditAnchors.authorities.quorumHelp')}</p>
        </fieldset>
        {save.isError && <p role="alert" className="alert-error text-base">{errorDetail(save.error)}</p>}
      </div>
    </Panel>
  )
}
