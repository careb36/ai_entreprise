import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CircleCheck, ShieldX } from 'lucide-react'
import { errorDetail } from '../../services/api'
import { useCheckpoints, useMakeCheckpoint, type AnchorCoverage } from '../../services/auditAnchors'
import { useAppStore } from '../../store/useAppStore'
import { FormActions, Panel, Spinner, StatusBadge, TABLE, TD, TH, TR } from '../../components/ui'

/**
 * Chain checkpoints (issue #872): where the live chain starts once older rows
 * are archived. An Owner makes one from an anchor whose proof a key the
 * factory does not hold verified; the backend checks it again on every read.
 */
export default function CheckpointsPanel({ coverage, editable }: { coverage: AnchorCoverage; editable: boolean }) {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const checkpoints = useCheckpoints(companyId, true)
  const make = useMakeCheckpoint(companyId)
  const rows = checkpoints.data?.checkpoints ?? []
  const after = rows.length ? rows[rows.length - 1].seq : 0
  const candidates = coverage.anchors.filter(a => a.state === 'verified' && !a.archived && a.seq > after)
  const [chosen, setChosen] = useState<number | ''>('')

  return (
    <Panel title={t('auditAnchors.checkpoints.title')}>
      <div className="space-y-3 p-3">
        <p className="text-xs text-fg-muted">{t('auditAnchors.checkpoints.help')}</p>
        {rows.length > 0 ? (
          <div className="overflow-x-auto">
            <table className={TABLE}>
              <thead>
                <tr>
                  <th className={`${TH} text-right`}>{t('auditAnchors.columns.seq')}</th>
                  <th className={TH}>{t('auditAnchors.columns.kind')}</th>
                  <th className={TH}>{t('auditAnchors.columns.state')}</th>
                  <th className={TH}>{t('auditAnchors.checkpoints.createdAt')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(c => (
                  <tr key={c.id} className={TR}>
                    <td className={`${TD} text-right tabular-nums`}>{c.seq}</td>
                    <td className={TD}>{c.anchor_kind ? t(`auditAnchors.kind.${c.anchor_kind}`) : '—'}</td>
                    <td className={TD} title={c.problem ?? undefined}>
                      {c.state === 'verified'
                        ? <StatusBadge icon={CircleCheck} tone="success" label={t('auditAnchors.state.verified')} />
                        : <StatusBadge icon={ShieldX} tone="danger" label={t('auditAnchors.checkpoints.unverified')} />}
                    </td>
                    <td className={`${TD} tabular-nums text-fg-muted`}>{c.created_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-xs text-fg-muted">{t('auditAnchors.checkpoints.none')}</p>
        )}
        {editable && (
          <FormActions>
            <label className="block">
              <span className="input-label">{t('auditAnchors.checkpoints.from')}</span>
              <select className="input" value={chosen} onChange={e => setChosen(e.target.value ? Number(e.target.value) : '')}>
                <option value="">{t('auditAnchors.checkpoints.choose')}</option>
                {candidates.map(a => (
                  <option key={a.id} value={a.id}>{t('auditAnchors.checkpoints.option', { kind: t(`auditAnchors.kind.${a.kind}`), seq: a.seq })}</option>
                ))}
              </select>
            </label>
            <button type="button" className="btn-primary btn-sm" disabled={make.isPending || chosen === ''}
              onClick={() => chosen !== '' && make.mutate(chosen)}>
              {make.isPending && <Spinner size={13} />}
              {t('auditAnchors.checkpoints.make')}
            </button>
          </FormActions>
        )}
        {make.isError && <p role="alert" className="alert-error text-base">{errorDetail(make.error)}</p>}
      </div>
    </Panel>
  )
}
