import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { FileSearch, MessageSquareQuote, RefreshCw, ShieldCheck, UserRound } from 'lucide-react'
import { ApiError, type AgentRunStatus } from '../services/api'
import { useAgentRun, useAgentRunVerifications, useCurrentRole, useVerifyAgentRun } from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { ReviewChanges } from '../components/ReviewChanges'
import { RunCostCard } from '../components/CostSummary'
import { ReviewPanel } from '../components/ReviewPanel'
import { RunLogViewer } from '../components/RunLogViewer'
import { Card, EmptyState, PageHeader } from '../components/ui'
import { useRunChanges } from '../services/reviewChanges'
import { parseRouteId } from '../lib/routeId'
import { isInHouseRun, TASK_WORKER_PRODUCER, taskOfRun } from '../lib/taskEvidence'
import { ClaimList } from './evidenceDetail/ClaimList'
import { CheckList, VerdictSummary } from './evidenceDetail/Checks'
import { EvidenceOriginNote, isSupplied } from './evidenceDetail/EvidenceOrigin'
import { VerificationHistory } from './evidenceDetail/VerificationHistory'
import { HumanReview, useReviewDraft } from './evidenceDetail/HumanReview'
import { ApprovalHistory, AuditSignatures } from './evidenceDetail/Records'

const SKELETON = 'skeleton motion-reduce:animate-none'
/** The run page's tabs: the evidence, and the files changed as a code review shows them. */
const RUN_TABS = ['overview', 'files'] as const

function RunDetail({ companyId, runId }: { companyId: number; runId: number }) {
  const { t } = useTranslation()
  const runQuery = useAgentRun(companyId, runId)
  const verificationsQuery = useAgentRunVerifications(companyId, runId)
  const run = runQuery.data
  const verifyMutation = useVerifyAgentRun(companyId, runId)
  const [searchParams, setSearchParams] = useSearchParams()
  const tab = searchParams.get('tab') === 'files' ? 'files' : 'overview'
  const changedFiles = useRunChanges(companyId, runId).data?.totals.files
  const role = useCurrentRole()
  const canReview = role === 'Owner' || role === 'Manager'
  // Outside the tab content: the Files tab unmounts the review form, not its draft.
  const reviewDraft = useReviewDraft()

  const verifications = verificationsQuery.data?.verifications ?? []
  const latestVerification = verifications[verifications.length - 1]

  if (runQuery.isLoading) {
    return <div role="status" className={`${SKELETON} h-48 rounded-xl`} aria-label={t('evidence.loading')} />
  }
  if (runQuery.isError || !run) {
    const notFound = runQuery.error instanceof ApiError && runQuery.error.status === 404
    return (
      <div className="space-y-3">
        <div role="alert" className="alert-error">{t(notFound ? 'evidence.notFound' : 'evidence.loadError', { id: runId })}</div>
        <div className="flex flex-wrap gap-2">
          {!notFound && (
            <button onClick={() => runQuery.refetch()} className="btn-tool">
              <RefreshCw size={13} aria-hidden="true" />{t('common.retry')}
            </button>
          )}
          <Link to="/evidence" className="btn-tool">{t('evidence.backToRuns')}</Link>
        </div>
      </div>
    )
  }

  const verdict: AgentRunStatus = latestVerification?.verdict ?? run.status
  const latestChecks = latestVerification?.checks ?? []
  // Evidence a caller sent is that caller's claim: it never sits under "Observed".
  const supplied = isSupplied(latestVerification?.evidence_origin)
  const task = taskOfRun(run)
  const hasClaims = Boolean(run.claims && Object.keys(run.claims).length > 0)

  return (
    <div className="space-y-4">
      <PageHeader
        breadcrumbs={[
          { label: t('nav.evidence', { defaultValue: 'Evidence' }), to: '/evidence' },
          { label: t('evidence.runCrumb', { id: runId, defaultValue: 'Run #{{id}}' }) },
        ]}
        title={task?.title ?? run.external_ref}
        subtitle={<span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
          <span>{t('evidence.detailTitle')}</span>
          {task?.title && <code className="break-all font-mono text-xs">{run.external_ref}</code>}
          <span className="tabular-nums">{t('evidence.version', { version: run.version })}</span>
          {run.producer !== TASK_WORKER_PRODUCER && <span className="chip">{run.producer}</span>}
          {task && <Link to={task.to} className="font-medium text-accent underline">{t('evidence.openTask')}</Link>}
        </span>}
      />

      {/* The verdict first and large, with what it rests on; the run's cost is further down. */}
      <VerdictSummary verdict={verdict} checks={latestChecks}
        restsOn={latestVerification?.rests_on} gaps={latestVerification?.not_checked} observedAt={latestVerification?.observed_at} />

      <div role="tablist" aria-label={t('review.tabs.label')} className="flex gap-1 border-b border-border">
        {RUN_TABS.map(name => (
          <button key={name} type="button" role="tab" aria-selected={tab === name}
            onClick={() => setSearchParams(name === 'files' ? { tab: 'files' } : {}, { replace: true })}
            className={`focus-ring -mb-px inline-flex items-center gap-1.5 rounded-t-md border-b-2 px-3 py-2 text-sm font-medium transition-colors motion-reduce:transition-none ${
              tab === name ? 'border-accent text-fg' : 'border-transparent text-fg-muted hover:text-fg'}`}>
            {t(`review.tabs.${name}`)}
            {name === 'files' && changedFiles !== undefined && <span className="count-pill">{changedFiles}</span>}
          </button>
        ))}
      </div>

      {tab === 'files' ? (
        <div className="space-y-4">
          <ReviewPanel companyId={companyId} runId={runId} canReview={canReview} />
          <ReviewChanges companyId={companyId} runId={runId} canComment={canReview} />
        </div>
      ) : <>
        {/* What the producer claimed and what the platform observed never share a surface: the claim is dashed
            under a speech mark, the observation solid under a shield, as on the board's cards. Each column
            keeps its own height. The observation comes first: on a phone it is the one read first. */}
        <section aria-labelledby="claim-observation-title" className="space-y-2">
          <h2 id="claim-observation-title" className="text-md font-semibold text-fg">{t('evidence.claimVsObservation')}</h2>
          <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <Card headingLevel={3} padding="none" className="min-w-0"
              title={supplied
                ? <span className="inline-flex items-center gap-1.5"><UserRound size={14} aria-hidden="true" className="text-warning" />{t('evidence.checkedSupplied')}</span>
                : <span className="inline-flex items-center gap-1.5"><ShieldCheck size={14} aria-hidden="true" className="text-success" />{t('evidence.observed')}</span>}
              actions={latestVerification && <EvidenceOriginNote verification={latestVerification} />}
              description={t(supplied ? 'evidence.suppliedHint' : 'evidence.observedHint')}>
              {verificationsQuery.isLoading ? (
                <div className="p-4"><div className={`${SKELETON} h-20 rounded-md`} /></div>
              ) : latestChecks.length ? <CheckList checks={latestChecks} />
                : <p className="p-4 text-sm text-fg-muted">{t('evidence.noObservations')}</p>}
            </Card>
            <Card variant="claim" headingLevel={3} padding="none" className="min-w-0"
              title={<span className="inline-flex items-center gap-1.5"><MessageSquareQuote size={14} aria-hidden="true" className="text-fg-muted" />{t('evidence.claimed')}</span>}
              description={t('evidence.claimedHint')}>
              <div className="p-4">
                {hasClaims ? <ClaimList claims={run.claims as Record<string, unknown>} />
                  : <p className="text-sm text-fg-muted">{t('evidence.noClaims')}</p>}
              </div>
            </Card>
          </div>
        </section>

        <HumanReview companyId={companyId} run={run} draft={reviewDraft} />
        {/* One verification with nothing to do about it says only what the verdict above says. */}
        {(verifications.length !== 1 || verificationsQuery.isError || !isInHouseRun(run)) && (
          <VerificationHistory verifications={verifications} isError={verificationsQuery.isError}
            onVerify={isInHouseRun(run) ? undefined : () => verifyMutation.mutate()} verifying={verifyMutation.isPending} verifyFailed={verifyMutation.isError} />
        )}
        <ApprovalHistory companyId={companyId} runId={runId} />
        <RunLogViewer companyId={companyId} runId={runId} />
        <RunCostCard companyId={companyId} runId={runId} />
        <AuditSignatures companyId={companyId} run={run} latestVerification={latestVerification} />
      </>}
    </div>
  )
}

export default function EvidenceDetail() {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)
  const { runId: rawRunId } = useParams()
  const runId = parseRouteId(rawRunId)

  if (companyId === null) {
    return <div className="page-container-reading"><EmptyState icon={FileSearch} title={t('evidence.selectCompany')} dashed /></div>
  }
  if (runId === null) {
    return <div className="page-container-reading space-y-3">
      <p role="alert" className="alert-error">{t('evidence.invalidId', { id: rawRunId })}</p>
      <Link to="/evidence" className="btn-tool">{t('evidence.backToRuns')}</Link>
    </div>
  }

  return <div className="page-container-reading"><RunDetail key={`${companyId}:${runId}`} companyId={companyId} runId={runId} /></div>
}
