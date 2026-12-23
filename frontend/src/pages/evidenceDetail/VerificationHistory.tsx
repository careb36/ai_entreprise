import { useTranslation } from 'react-i18next'
import { ArrowRight, ShieldCheck } from 'lucide-react'
import type { AgentRunVerification } from '../../services/api'
import { ServerText } from '../../components/ServerText'
import { Verdict } from '../../components/Verdict'
import { Button, MachineName, Panel } from '../../components/ui'
import { diffChecks, type CheckChange } from '../../lib/verificationDiff'
import { CheckOutcome, OutcomeCounts } from './Checks'
import { EvidenceOriginNote } from './EvidenceOrigin'

function ChangeRow({ change }: { change: CheckChange }) {
  const { t } = useTranslation()
  return (
    <li className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
      <MachineName vocabulary="check" name={change.name} className="font-semibold text-fg" />
      {change.kind === 'changed' && <>
        <CheckOutcome outcome={change.from} />
        <ArrowRight size={12} aria-label={t('evidence.history.became')} className="text-fg-subtle" />
        <CheckOutcome outcome={change.to} />
      </>}
      {change.kind === 'added' && <>
        <span className="text-xs text-fg-subtle">{t('evidence.history.added')}</span>
        <CheckOutcome outcome={change.to} />
      </>}
      {change.kind === 'removed' && <>
        <span className="text-xs text-fg-subtle">{t('evidence.history.removed')}</span>
        <CheckOutcome outcome={change.from} />
      </>}
      {change.kind !== 'removed' && change.observation && (
        <span className="w-full break-words text-xs text-fg-muted"><ServerText message={change.message ?? {}} stored={change.observation} block /></span>
      )}
    </li>
  )
}

/**
 * Every verification of the run, each read against the one before it (issue
 * #793, phase 6): the first gives its counts, each later one only the checks
 * whose outcome moved, appeared or went away. The full checks of the latest
 * are in the Observed panel above, so nothing is lost and nothing repeats.
 */
export function VerificationHistory({ verifications, isError, onVerify, verifying, verifyFailed }: {
  verifications: readonly AgentRunVerification[]
  isError: boolean
  /** Absent for the factory's own runs: only the platform verifies those. */
  onVerify?: () => void
  verifying: boolean
  verifyFailed: boolean
}) {
  const { t, i18n } = useTranslation()
  return (
    <Panel title={t('evidence.verificationHistory')}
      actions={onVerify && <Button size="sm" variant="ghost" icon={ShieldCheck} loading={verifying} onClick={onVerify}>{t('evidence.verify')}</Button>}>
      {verifyFailed && <p role="alert" className="px-3 pt-2.5 text-sm text-danger">{t('evidence.verifyError')}</p>}
      {isError ? <p role="alert" className="px-3 py-2.5 text-sm text-danger">{t('evidence.historyError')}</p> :
        verifications.length === 0 ? <p className="px-3 py-2.5 text-sm text-fg-muted">{t('evidence.noVerifications')}</p> : (
          <ol className="data-list" aria-label={t('evidence.verificationHistory')}>
            {verifications.map((verification, index) => {
              const checks = verification.checks ?? []
              const previous = index > 0 ? verifications[index - 1] : null
              const changes = previous ? diffChecks(previous.checks ?? [], checks) : []
              return (
                <li key={verification.id} className="data-row space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs text-fg-subtle tabular-nums">#{index + 1}</span>
                    <Verdict status={verification.verdict} compact />
                    <time dateTime={verification.observed_at} className="text-xs text-fg-subtle tabular-nums">
                      {new Date(verification.observed_at).toLocaleString(i18n.language)}
                    </time>
                    <EvidenceOriginNote verification={verification} />
                  </div>
                  {!previous ? (
                    <p className="text-sm">
                      {checks.length > 0
                        ? <>{t('evidence.history.first', { count: checks.length })} <OutcomeCounts checks={checks} /></>
                        : <span className="text-fg-muted">{t('evidence.noChecksYet')}</span>}
                    </p>
                  ) : changes.length === 0 ? (
                    <p className="text-sm text-fg-muted">{t('evidence.history.unchanged', { n: index })}</p>
                  ) : (
                    <>
                      <p className="text-xs font-semibold text-fg-muted">{t('evidence.history.changedSince', { n: index, count: changes.length })}</p>
                      <ul className="space-y-1.5">
                        {changes.map((change, changeIndex) => <ChangeRow key={`${change.name}-${changeIndex}`} change={change} />)}
                      </ul>
                    </>
                  )}
                </li>
              )
            })}
          </ol>
        )}
    </Panel>
  )
}
