import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { AlertTriangle, BookCheck, CheckCircle2, PauseOctagon, RefreshCw, ShieldAlert, ShieldCheck, Undo2 } from 'lucide-react'
import { useAgentRuns, useCurrentRole, useInbox, useReviewerRecord, useSprints, useUpdateBacklogItem } from '../hooks/useQueries'
import { secondAttempts } from '../lib/learningTrend'
import { useAppStore } from '../store/useAppStore'
import { ALL_ROLES, errorDetail, type AgentRunListItem, type InboxBlockedTask, type InboxProposal } from '../services/api'
import type { InboxWithManager, ManagerDecision } from '../services/manager'
import { ClientBriefCard, ManagerDecisions, ManagerSuggestion } from './ManagerDecisions'
import { ClientRequestBox } from './ClientRequestBox'
import { IntakeQueue } from './IntakeQueue'
import { Badge, Button, ButtonLink, Card, EmptyState, Field, PageHeader, Textarea } from './ui'

// The note written on the task when a person sends it back to work. Not
// translated: the backend recognises it (services/tasks/board.py SEND_BACK_MARKER)
// and restarts the rework budgets after it. The reason after the colon is the
// agent's rework feedback (services/tasks/board.py send_back_reason).
const SEND_BACK_PREFIX = 'Sent back to work by a person: '
// The note written when a person accepts an approved high-risk delivery.
const ACCEPT_COMMENT = 'High-risk delivery accepted by a person.'

/**
 * The company's agents do the work; this page is what they need a person
 * for: tasks blocked until someone acts, procedure proposals waiting for a
 * Manager, and runs nobody has decided on.
 */
function Section({ id, title, count, children }: { id: string; title: string; count: number; children: React.ReactNode }) {
  return (
    <section aria-labelledby={`inbox-${id}`} className="space-y-3">
      <h2 id={`inbox-${id}`} className="flex items-center gap-2 text-md font-semibold text-fg">
        {title}
        {count > 0 && <Badge tone="accent">{count}</Badge>}
      </h2>
      {children}
    </section>
  )
}

function BlockedTask({ task, canManage }: { task: InboxBlockedTask & { suggestion?: ManagerDecision | null }; canManage: boolean }) {
  const { t } = useTranslation()
  const update = useUpdateBacklogItem()
  const accept = useUpdateBacklogItem()
  const [asking, setAsking] = useState(false)
  const [reason, setReason] = useState('')
  const sendBack = () => update.mutate({
    itemId: task.id,
    data: { status: 'todo', comment: SEND_BACK_PREFIX + reason.trim() },
  })
  const acceptDelivery = () => accept.mutate({
    itemId: task.id,
    data: { status: 'done', comment: ACCEPT_COMMENT },
  })
  const pending = update.isPending || accept.isPending

  return (
    <Card as="article" className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-start sm:justify-between">
      <div className="min-w-0 flex-1 space-y-1">
        <Link to={`/sprints/${task.sprint_id}/tasks/${task.id}`} className="block truncate text-base font-semibold text-fg hover:text-accent hover:underline">
          {task.title}
        </Link>
        <p className="text-xs text-fg-subtle">
          {task.sprint_name}
          {task.assignee && ` · ${task.assignee}`}
          {task.frozen && ` · ${t('inbox.frozen', { defaultValue: 'frozen by an operator' })}`}
        </p>
        {task.risk_hold && (
          <p className="flex items-center gap-1 text-xs font-semibold text-amber-300">
            <ShieldAlert size={12} aria-hidden="true" />
            {t('inbox.riskHold', { defaultValue: 'Approved by QA, but high risk: a person accepts it or sends it back.' })}
          </p>
        )}
        {task.reason && <p className="break-words text-xs text-gray-400">{task.reason}</p>}
        {task.owner_action && (
          <Link to="/company/owner-actions" className="text-xs font-semibold text-sky-300 underline">
            {t('ownerActions.runFromApp')}
          </Link>
        )}
        <ManagerSuggestion suggestion={task.suggestion} />
        {task.triage && (
          <p className="break-words text-xs text-sky-200/80">
            <span className="font-semibold">
              {task.triage.decision === 'retry'
                ? t('inbox.triageRetry', { defaultValue: 'ScrumMaster: another attempt in the next sprint.' })
                : t('inbox.triagePerson', { defaultValue: 'ScrumMaster: leave it for a person.' })}
            </span>
            {task.triage.why && ` ${task.triage.why}`}
            {task.triage.brief && ` ${t('inbox.triageBrief', { brief: task.triage.brief, defaultValue: 'Brief: {{brief}}' })}`}
          </p>
        )}
        {update.isError && (
          <p role="alert" className="text-xs text-red-300">
            {t('inbox.sendBackError', { message: errorDetail(update.error), defaultValue: 'Could not send it back: {{message}}' })}
          </p>
        )}
        {accept.isError && (
          <p role="alert" className="text-xs text-red-300">
            {t('inbox.acceptError', { message: errorDetail(accept.error), defaultValue: 'Could not accept it: {{message}}' })}
          </p>
        )}
      </div>
      {canManage && !task.frozen && (
        <div className="flex shrink-0 gap-2 self-start">
          {task.risk_hold && (
            <Button size="sm" variant="primary" icon={CheckCircle2} loading={accept.isPending} disabled={pending} onClick={acceptDelivery}>
              {t('inbox.accept', { defaultValue: 'Accept' })}
            </Button>
          )}
          {!asking && (
            <Button size="sm" icon={Undo2} disabled={pending} onClick={() => setAsking(true)}>
              {t('inbox.sendBack', { defaultValue: 'Send back to work' })}
            </Button>
          )}
        </div>
      )}
      {canManage && !task.frozen && asking && (
        <form
          className="flex w-full flex-col gap-2 sm:max-w-md"
          onSubmit={(e) => { e.preventDefault(); if (reason.trim()) sendBack() }}
        >
          <Field label={t('inbox.sendBackReason', { defaultValue: 'What should the agent change? It reads this before its next attempt.' })}>
            <Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} maxLength={1500} />
          </Field>
          <div className="flex gap-2">
            <Button type="submit" size="sm" variant="primary" icon={Undo2} loading={update.isPending} disabled={pending || !reason.trim()}>
              {t('inbox.sendBackConfirm', { defaultValue: 'Send back with this reason' })}
            </Button>
            <Button size="sm" variant="ghost" disabled={pending} onClick={() => { setAsking(false); setReason('') }}>
              {t('common.cancel')}
            </Button>
          </div>
        </form>
      )}
    </Card>
  )
}

function Proposal({ proposal }: { proposal: InboxProposal }) {
  const { t } = useTranslation()
  const role = proposal.role === ALL_ROLES ? t('procedures.everyRole', { defaultValue: 'Every role' }) : proposal.role
  return (
    <Card as="article" className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <p className="truncate text-base font-semibold text-fg">{proposal.title}</p>
        <p className="text-xs text-fg-subtle">
          {t('inbox.proposalMeta', { role, who: proposal.proposed_by, defaultValue: '{{role}} · proposed by {{who}}' })}
        </p>
      </div>
      <ButtonLink to="/company/procedures" size="sm" variant="primary" className="self-start sm:self-auto">
        {t('inbox.decide', { defaultValue: 'Decide' })}
      </ButtonLink>
    </Card>
  )
}

function PendingRuns({ companyId }: { companyId: number }) {
  const { t } = useTranslation()
  // The company's own runs are decided by the review loop; only other
  // producers' runs wait for a person. The server leaves them out (one list of
  // in-house producers, the same the inbox counts by).
  const { data, isLoading, isError, refetch } = useAgentRuns(companyId, { limit: 500, exclude_in_house: true })
  const runs = (data?.agent_runs ?? []).filter(run => run.latest_approval === null)
  // The Reviewer agent's suggestions are claims; this is what the decisions
  // people recorded say about them, beside what the Verifier's verdict alone
  // would have decided.
  const record = useReviewerRecord(companyId).data
  const recordLine = record && record.decided > 0 ? (
    <p role="note" className="text-xs text-gray-400">
      {t('governance.reviewerRecord', { agent: record.agent_agreed, total: record.decided })}
      {record.agent_unusable > 0 && t('governance.reviewerUnusable', { n: record.agent_unusable })}
      {record.verifier_called > 0
        ? t('governance.reviewerVerifier', { verifier: record.verifier_agreed, called: record.verifier_called })
        : t('governance.reviewerVerifierNone')}
    </p>
  ) : null

  if (isLoading) {
    return <div role="status" className="space-y-3" aria-label={t('common.loading')}>
      {[1, 2, 3].map(item => <div key={item} className="skeleton h-20 rounded-lg" />)}
    </div>
  }

  if (isError) {
    return <div role="alert" className="alert-error flex items-center justify-between gap-3">
      <span>{t('governance.fetchError')}</span>
      <Button size="sm" variant="ghost" icon={RefreshCw} onClick={() => refetch()}>{t('common.refresh')}</Button>
    </div>
  }

  if (runs.length === 0) {
    return <div className="space-y-3">
      {recordLine}
      <p className="flex items-center gap-1.5 text-base text-fg-muted">
        <CheckCircle2 size={14} aria-hidden="true" className="text-success" />{t('governance.noPendingRuns')}
      </p>
    </div>
  }

  return (
    <div className="space-y-3">
      <p className="text-base text-fg-muted">{runs.length} {t('governance.pendingRuns')}</p>
      {recordLine}
      {runs.map((run: AgentRunListItem) => (
        <Card as="article" key={run.id} className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <p className="text-base font-semibold text-fg">{run.producer}{run.agent_role ? ` · ${run.agent_role}` : ''}</p>
            <p className="truncate font-mono text-xs text-fg-subtle">{run.external_ref}</p>
            {/* A suggestion is a claim: the decision is taken on the evidence page. */}
            {run.reviewed_by && (
              <p className="mt-1 text-xs text-gray-400">
                {run.suggested_decision
                  ? t('governance.suggestion', { decision: t(`evidence.approval.${run.suggested_decision}`) })
                  : t('governance.suggestionUnusable')}
              </p>
            )}
          </div>
          <ButtonLink to={`/evidence/${run.id}`} size="sm" variant="primary" className="self-start sm:self-auto">
            {t('governance.reviewRun')}
          </ButtonLink>
        </Card>
      ))}
    </div>
  )
}

function Inbox({ companyId }: { companyId: number }) {
  const { t, i18n } = useTranslation()
  const role = useCurrentRole()
  const canManage = role === 'Owner' || role === 'Manager'
  const inbox = useInbox(companyId)
  const data = inbox.data as InboxWithManager | undefined
  const blocked = data?.blocked_tasks ?? []
  const proposals = inbox.data?.proposals ?? []
  // How earlier second attempts went, counted from the closed sprints' boards:
  // the evidence beside the ScrumMaster's advice when a person decides what to
  // do with a blocked task. Only fetched while there is one to decide on.
  const sprints = useSprints(blocked.length > 0 ? companyId : null)
  const record = secondAttempts(sprints.data ?? [])

  return (
    <div className="space-y-8">
      {inbox.isError && (
        <div role="alert" className="alert-error flex items-center justify-between gap-3">
          <span>{t('inbox.loadError', { message: errorDetail(inbox.error), defaultValue: 'Could not load what needs you: {{message}}' })}</span>
          <Button size="sm" variant="ghost" icon={RefreshCw} onClick={() => inbox.refetch()}>{t('common.refresh')}</Button>
        </div>
      )}
      <Section id="blocked" title={t('inbox.blockedTitle', { defaultValue: 'Tasks blocked until someone acts' })} count={blocked.length}>
        {inbox.isLoading ? (
          <div role="status" aria-label={t('common.loading')} className="skeleton h-20 rounded-lg" />
        ) : blocked.length === 0 ? (
          <p className="text-base text-fg-subtle">{t('inbox.noBlocked', { defaultValue: 'No task is waiting for a person.' })}</p>
        ) : (
          <>
            <p className="flex items-center gap-1.5 text-xs text-fg-subtle">
              <PauseOctagon size={12} aria-hidden="true" />
              {t('inbox.blockedHint', { defaultValue: 'The agents gave up on these after the rework limit. Send one back to work, or close it on its board.' })}
            </p>
            {record.total > 0 && (
              <p className="text-xs text-gray-400">
                {t('inbox.secondAttemptsRecord', {
                  done: record.done,
                  total: record.total,
                  briefedDone: record.briefed_done,
                  briefed: record.briefed,
                  defaultValue: "So far {{done}} of {{total}} second attempts got done; with the ScrumMaster's brief, {{briefedDone}} of {{briefed}}.",
                })}
              </p>
            )}
            {blocked.map(task => <BlockedTask key={task.id} task={task} canManage={canManage} />)}
          </>
        )}
      </Section>
      <Section id="proposals" title={t('inbox.proposalsTitle', { defaultValue: 'Procedure proposals waiting for a decision' })} count={proposals.length}>
        {inbox.isLoading ? null : proposals.length === 0 ? (
          <p className="text-base text-fg-subtle">{t('inbox.noProposals', { defaultValue: 'No proposal is waiting.' })}</p>
        ) : (
          <>
            <p className="flex items-center gap-1.5 text-xs text-fg-subtle">
              <BookCheck size={12} aria-hidden="true" />
              {t('inbox.proposalsHint', { defaultValue: 'The ScrumMaster proposed these after a sprint with rework or blocked tasks; the board\'s numbers will judge them.' })}
            </p>
            {proposals.map(proposal => <Proposal key={proposal.id} proposal={proposal} />)}
          </>
        )}
      </Section>
      <Section id="runs" title={t('inbox.runsTitle', { defaultValue: 'Runs awaiting a decision' })} count={inbox.data?.pending_runs ?? 0}>
        <PendingRuns companyId={companyId} />
      </Section>
      {(inbox.data?.owner_actions ?? []).length > 0 && (
        <Section id="owner-actions" title={t('ownerActions.inboxTitle')} count={0}>
          <ul className="space-y-1 text-base text-fg">
            {(inbox.data?.owner_actions ?? []).map(action => (
              <li key={action.name}>
                <Link to="/company/owner-actions" className="text-accent hover:underline">{t(`ownerActions.actions.${action.name}.title`)}</Link>{' '}
                <span className="text-xs text-fg-subtle">{t('ownerActions.runFromApp')}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {(inbox.data?.run_window_waiting ?? []).length > 0 && (
        <Section id="run-window" title={t('runWindow.inboxTitle')} count={0}>
          <ul className="space-y-1 text-base text-fg">
            {(inbox.data?.run_window_waiting ?? []).map(wait => (
              <li key={wait.sprint_id}>
                <Link to={`/sprints/${wait.sprint_id}`} className="text-accent hover:underline">{wait.sprint_name}</Link>{' '}
                {t('runWindow.waiting', { time: new Date(wait.until).toLocaleString(i18n.language, { weekday: 'short', hour: '2-digit', minute: '2-digit' }) })}
              </li>
            ))}
          </ul>
        </Section>
      )}
      <ManagerDecisions decisions={data?.agent_decisions ?? []} canManage={canManage} />
      <IntakeQueue companyId={companyId} canManage={canManage} />
      <ClientBriefCard companyId={companyId} />
      {canManage && <ClientRequestBox companyId={companyId} />}
      {/* Configuration, not work: the Manager's policy lives in Settings. */}
      <p className="flex items-center gap-1.5 border-t border-border pt-4 text-xs text-fg-muted">
        <ShieldCheck size={13} aria-hidden="true" />
        <Link to="/settings/autonomy" className="text-accent hover:underline">
          {t('manager.policy.title', { defaultValue: 'What the Manager agent may decide alone' })}
        </Link>
        <span>{t('governance.policyInSettings')}</span>
      </p>
    </div>
  )
}

export const GovernancePanel: React.FC = () => {
  const { t } = useTranslation()
  const companyId = useAppStore(state => state.companyId)

  return (
    <div>
      <PageHeader title={t('nav.review', { defaultValue: 'Review' })}
        subtitle={t('inbox.subtitle', { defaultValue: 'What the company needs you for. The agents do the rest.' })} />
      {companyId === null
        ? <EmptyState icon={AlertTriangle} dashed title={t('evidence.selectCompany')} />
        : <Inbox companyId={companyId} />}
    </div>
  )
}
