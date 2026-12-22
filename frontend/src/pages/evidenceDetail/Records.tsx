import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ShieldAlert, ShieldCheck, ShieldQuestion } from 'lucide-react'
import { ApiError, type AgentRun, type AgentRunVerification } from '../../services/api'
import { useAgentRunApprovals, useAuditVerification } from '../../hooks/useQueries'
import { Badge, Disclosure, EmptyPanel, MachineName, Panel, type BadgeTone } from '../../components/ui'

const SKELETON = 'skeleton motion-reduce:animate-none'
const SIGNATURE_STATUSES = ['valid', 'invalid', 'unsigned', 'legacy'] as const
type SignatureStatus = typeof SIGNATURE_STATUSES[number]

const SIGNATURE_LOOK: Record<SignatureStatus, { tone: BadgeTone; icon: typeof ShieldCheck }> = {
  valid: { tone: 'success', icon: ShieldCheck },
  invalid: { tone: 'danger', icon: ShieldAlert },
  unsigned: { tone: 'warning', icon: ShieldQuestion },
  legacy: { tone: 'neutral', icon: ShieldQuestion },
}

/** The people's decisions recorded on the run, newest last. */
export function ApprovalHistory({ companyId, runId }: { companyId: number; runId: number }) {
  const { t, i18n } = useTranslation()
  const approvalsQuery = useAgentRunApprovals(companyId, runId)
  const approvals = approvalsQuery.data?.approvals ?? []
  if (approvalsQuery.data && approvals.length === 0) {
    return <EmptyPanel title={t('evidence.approvalHistory')} note={t('evidence.noApprovals')} />
  }
  return (
    <Panel title={t('evidence.approvalHistory')}>
      {approvalsQuery.isLoading ? <div className="p-3"><div className={`${SKELETON} h-16 rounded-md`} /></div> :
        approvalsQuery.isError ? <p role="alert" className="px-3 py-2.5 text-sm text-danger">{t('evidence.historyError')}</p> :
          (
            <ol className="data-list">
              {approvals.map(approval => (
                <li key={approval.id} className="data-row">
                  <p className="text-sm font-semibold text-fg">
                    {t(`evidence.approval.${approval.decision}`)} · {approval.approver_name}
                  </p>
                  <time dateTime={approval.decided_at} className="text-xs text-fg-subtle tabular-nums">
                    {new Date(approval.decided_at).toLocaleString(i18n.language)}
                  </time>
                  {approval.feedback && <p className="mt-1.5 max-w-prose whitespace-pre-wrap text-sm leading-relaxed text-fg-muted">{approval.feedback}</p>}
                  {approval.rejection_category && <p className="text-meta mt-1">{t('evidence.category')}: {t(`evidence.categoryValues.${approval.rejection_category}`)}</p>}
                </li>
              ))}
            </ol>
          )}
    </Panel>
  )
}

function SignatureBadge({ status, testId, children }: { status: SignatureStatus; testId: string; children: React.ReactNode }) {
  const look = SIGNATURE_LOOK[status]
  return <span data-testid={testId} className="inline-flex tabular-nums"><Badge tone={look.tone} icon={look.icon}>{children}</Badge></span>
}

/**
 * Whether the audit rows of this run carry a valid signature: the counts on
 * the closed line, the rows (in the backend's words) one click away. An
 * invalid signature opens them.
 */
export function AuditSignatures({ companyId, run, latestVerification }: {
  companyId: number
  run: AgentRun
  latestVerification?: AgentRunVerification
}) {
  const { t } = useTranslation()
  const auditQuery = useAuditVerification(run.external_ref ?? null, companyId)
  const audit = auditQuery.data
  const [open, setOpen] = useState<boolean | null>(null)
  const counted = audit ? SIGNATURE_STATUSES.filter(status => audit.summary[status] > 0) : []
  return (
    <section aria-label={t('evidence.signatureStatus')}>
      <Disclosure summary={t('evidence.signatureStatus')} open={open ?? Boolean(audit?.summary.invalid)} onOpenChange={setOpen}
        actions={counted.length > 0 && (
          <span className="flex flex-wrap justify-end gap-1.5">
            {counted.map(status => (
              <SignatureBadge key={status} status={status} testId={`signature-${status}`}>
                {t(`evidence.signature.${status}`)}: {audit?.summary[status]}
              </SignatureBadge>
            ))}
          </span>
        )}>
      <div className="space-y-3">
        {auditQuery.isLoading ? <div className={`${SKELETON} h-16 rounded-md`} /> :
          auditQuery.error instanceof ApiError && auditQuery.error.status === 404 ? (
            <p className="text-sm text-fg-muted">{t('evidence.noAuditRows')}</p>
          ) : auditQuery.isError ? (
            <p role="alert" className="text-sm text-danger">{t('evidence.auditError')}</p>
          ) : audit ? (
            <>
              <h3 className="text-xs font-semibold text-fg-muted">{t('evidence.auditLineage')}</h3>
              {audit.rows.length === 0 ? <p className="text-sm text-fg-muted">{t('evidence.noAuditRows')}</p> :
                <ul className="data-list -mx-4 border-t border-border">
                  {audit.rows.map(row => (
                    <li key={row.id} className="data-row flex flex-wrap items-center gap-2 py-2 text-sm">
                      <span className="font-mono text-xs tabular-nums text-fg-subtle">#{row.id}</span>
                      <MachineName vocabulary="auditAction" name={row.action} className="text-fg" />
                      {row.legacy && (
                        <span data-testid="legacy-company" className="inline-flex"><Badge tone="neutral">{t('evidence.legacyCompany')}</Badge></span>
                      )}
                      <SignatureBadge status={row.status} testId={`signature-row-${row.status}`}>
                        {t(`evidence.signature.${row.status}`)}
                      </SignatureBadge>
                    </li>
                  ))}
                </ul>}
            </>
          ) : null}
        <p className="text-meta tabular-nums">
          {t('evidence.runAuditId')}: {run.audit_log_id ?? t('evidence.notRecorded')}
          {latestVerification?.audit_log_id !== undefined && latestVerification.audit_log_id !== null
            ? ` · ${t('evidence.latestVerificationAuditId')}: ${latestVerification.audit_log_id}` : ''}
        </p>
      </div>
      </Disclosure>
    </section>
  )
}
