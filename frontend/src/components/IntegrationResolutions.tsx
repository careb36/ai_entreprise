/**
 * DevOps's attempts at a sprint integration's merge conflicts (issue #781),
 * newest first, beside the integration they were made on. The resolver's
 * answer, and a refusal's reason, is a claim; the per-file checks and the
 * commit are what the workspace daemon observed, and only a `committed`
 * attempt was written to the sprint branch. What the resolver proposed (each
 * region's text, the lines it names as dropped and why) is shown apart from
 * the daemon's checks, so a person deciding a `needs_person` attempt sees both.
 * Beside them, the checks the platform ran on the merged tree (the suite, the
 * type check and the lint: each the daemon's exit status, never the agent's
 * word): the integration's own, or, after a committed resolution, those of the
 * integration that followed it. A failed one holds the merge for a person.
 * A `needs_person` attempt shows the claim and the observations side by side,
 * and a Manager may accept it there (`ResolutionAccept`), as written or edited
 * first (`ResolutionEdit`); the acceptance, the person's edit (their claim)
 * and what the daemon observed then are shown apart from DevOps's attempt.
 */
import { useTranslation } from 'react-i18next'
import { Ban, CheckCircle2, CircleAlert, FileWarning, ShieldCheck, UserCheck, XCircle } from 'lucide-react'
import type {
  ConflictResolution, IntegrationHistoryEntry, MergedTreeCheck, ResolutionAcceptance, ResolutionClaim,
  ResolutionFileCheck, ResolutionObserved,
} from '../services/integration'
import { ResolutionAccept } from './ResolutionAccept'
import { StatusBadge, type StatusLook, statusLook } from './ui'

const LOOKS: Record<string, StatusLook> = {
  committed: { icon: CheckCircle2, tone: 'success' },
  needs_person: { icon: UserCheck, tone: 'warning' },
  refused: { icon: Ban, tone: 'warning' },
  unusable: { icon: FileWarning, tone: 'warning' },
  failed: { icon: XCircle, tone: 'danger' },
  checks_failed: { icon: CircleAlert, tone: 'danger' },
}

const CHECK_LOOKS: Record<string, StatusLook> = {
  pass: { icon: CheckCircle2, tone: 'success' },
  refuted: { icon: XCircle, tone: 'danger' },
  unverifiable: { icon: CircleAlert, tone: 'warning' },
}

/** One check on the merged tree: the platform's observation, never a claim. */
function MergedCheck({ check }: { check: MergedTreeCheck }) {
  const { t } = useTranslation()
  const look = statusLook(CHECK_LOOKS, check.outcome)
  return (
    <li className="flex flex-wrap items-center gap-2">
      <StatusBadge icon={look.icon} tone={look.tone}
        label={t(`conflictResolution.checkOutcome.${check.outcome}`, { defaultValue: check.outcome })} />
      <span className="text-fg">{t(`conflictResolution.check.${check.check}`, { defaultValue: check.check })}</span>
      {check.folder && <code className="font-mono text-fg-muted">{check.folder}/</code>}
      <span className="text-fg-muted">{check.observation}</span>
    </li>
  )
}

/** The checks of *entry*'s merged tree, or a note that none ran there yet. */
function MergedChecks({ entry }: { entry: IntegrationHistoryEntry | undefined }) {
  const { t } = useTranslation()
  if (!entry) return <p className="border-t border-surface-700 px-3 py-2 text-meta">{t('conflictResolution.mergedChecksPending')}</p>
  const checks = entry.checks ?? []
  return (
    <div className="space-y-1 border-t border-surface-700 px-3 py-2">
      <p className="flex items-center gap-1.5 text-fg-muted">
        <ShieldCheck size={12} aria-hidden="true" className="shrink-0" />
        {t('conflictResolution.mergedChecks', { id: entry.id })}
      </p>
      {entry.checks_note && <p className="text-meta">{entry.checks_note}</p>}
      {checks.length > 0 && (
        <ul className="space-y-0.5" aria-label={t('conflictResolution.mergedChecks', { id: entry.id })}>
          {checks.map((check, i) => <MergedCheck key={`${check.check}-${check.folder}-${i}`} check={check} />)}
        </ul>
      )}
    </div>
  )
}

/** Whose merged-tree checks a row shows: its own, else after a committed attempt the next integration's. */
function checksFor(history: IntegrationHistoryEntry[], row: IntegrationHistoryEntry): IntegrationHistoryEntry | null | undefined {
  if ((row.checks?.length ?? 0) > 0 || row.checks_note) return row
  if (!(row.resolutions ?? []).some(a => a.status === 'committed')) return null
  const index = history.indexOf(row)
  return index > 0 ? history[index - 1] : undefined
}

/** The resolver's proposal: a claim, written to the branch only if the daemon committed it. */
function Claim({ claim, open = false, title }: { claim: ResolutionClaim; open?: boolean; title?: string }) {
  const { t } = useTranslation()
  return (
    <details className="rounded border border-surface-700 px-2 py-1" open={open}>
      <summary className="cursor-pointer text-fg">{title ?? t('conflictResolution.claimTitle')}</summary>
      <div className="mt-1 space-y-1.5">
        {claim.files.map(file => file.regions.map((text, i) => (
          <div key={`${file.path}-${i}`}>
            <p className="text-fg-muted">
              {t('conflictResolution.region', { path: file.path, number: i + 1 })}
            </p>
            {text === null
              ? <p className="text-meta">{t('conflictResolution.regionNotKept')}</p>
              : <pre className="overflow-x-auto whitespace-pre rounded bg-surface-900 p-1.5 font-mono text-fg">{text}</pre>}
          </div>
        )))}
        {claim.drops.length > 0 && (
          <ul className="list-disc pl-5 text-warning" aria-label={t('conflictResolution.namedDrops')}>
            {claim.drops.map((drop, i) => (
              <li key={i}>
                {t('conflictResolution.namedDrop', { path: drop.path, side: drop.side })}{' '}
                <code className="font-mono">{drop.line}</code>: {drop.reason}
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  )
}

/** What the daemon measured of one file beyond pass or fail, when it measured it. */
function Measured({ check }: { check: ResolutionFileCheck }) {
  const { t } = useTranslation()
  const facts: string[] = []
  if (check.outside_unchanged === true) facts.push(t('conflictResolution.outsideKept'))
  if (check.outside_unchanged === false) facts.push(t('conflictResolution.outsideChanged'))
  if (check.tests?.unverifiable) facts.push(t('conflictResolution.testsUnverifiable'))
  else if (check.tests) facts.push(t('conflictResolution.testsKept', { kept: check.tests.kept, required: check.tests.required }))
  if (facts.length === 0 && !check.dropped?.length) return null
  return (
    <div className="pl-5 text-fg-muted">
      {facts.length > 0 && <p>{facts.join(' · ')}</p>}
      {(check.dropped?.length ?? 0) > 0 && (
        <ul className="list-disc pl-5 text-warning" aria-label={t('conflictResolution.observedDrops')}>
          {check.dropped?.map((drop, i) => (
            <li key={i}>
              {t('conflictResolution.observedDrop', { side: drop.side })} <code className="font-mono">{drop.line}</code>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** What the daemon observed of a resolution: its checks per file and the commit, never a claim. */
function Observed({ observed }: { observed: ResolutionObserved }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-1">
      <p className="flex items-center gap-1.5 text-fg-muted">
        <ShieldCheck size={12} aria-hidden="true" className="shrink-0" />
        {t('conflictResolution.observedTitle')}
        {observed.commit && (
          <> · {t('conflictResolution.commit')} <code className="font-mono text-fg">{observed.commit.slice(0, 7)}</code></>
        )}
      </p>
      {observed.held && <p className="text-warning">{t('conflictResolution.held')}</p>}
      {observed.problems.length > 0 && (
        <ul className="list-disc pl-5 text-danger" aria-label={t('conflictResolution.problems')}>
          {observed.problems.map((p, i) => <li key={i}>{p}</li>)}
        </ul>
      )}
      {observed.file_checks.length > 0 && (
        <ul className="space-y-0.5" aria-label={t('conflictResolution.fileChecks')}>
          {observed.file_checks.map((check, i) => (
            <li key={`${check.path}-${i}`}>
              <div className="flex flex-wrap items-center gap-2">
                {check.ok
                  ? <CheckCircle2 size={12} aria-hidden="true" className="text-success" />
                  : <XCircle size={12} aria-hidden="true" className="text-danger" />}
                <code className="font-mono text-fg">{check.path}</code>
                <span className="text-fg-muted">
                  {check.ok ? t('conflictResolution.checkPassed') : t('conflictResolution.checkFailed')}
                </span>
                {(check.problems?.length ?? 0) > 0 && (
                  <span className="text-danger">{check.problems?.join('; ')}</span>
                )}
              </div>
              <Measured check={check} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

const ACCEPT_LOOKS: Record<string, StatusLook> = {
  committed: { icon: CheckCircle2, tone: 'success' },
  not_committed: { icon: XCircle, tone: 'danger' },
}

/** A person's acceptance of a held attempt: who and when (records), and what the daemon observed then. */
function Acceptance({ accepted }: { accepted: ResolutionAcceptance }) {
  const { t } = useTranslation()
  const look = statusLook(ACCEPT_LOOKS, accepted.status)
  return (
    <div className="space-y-1 rounded border border-surface-700 px-2 py-1">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge icon={look.icon} tone={look.tone}
          label={t(`conflictResolution.acceptance.${accepted.status}`, { defaultValue: accepted.status })} />
        <span className="text-fg-muted">
          {t('conflictResolution.acceptedBy', { name: accepted.by, sod: t(`conflictResolution.sod.${accepted.sod}`, { defaultValue: accepted.sod }) })}
        </span>
      </div>
      {accepted.edit && (
        <Claim claim={{ files: accepted.edit.files, drops: accepted.edit.drops, truncated: false }}
          title={t('conflictResolution.edit.claimTitle', { name: accepted.edit.by, hash: accepted.edit.sha256.slice(0, 12) })} />
      )}
      <Observed observed={accepted.observed} />
    </div>
  )
}

interface AcceptTarget { sprintId: number; integrationId: number; index: number }

function Attempt({ attempt, accept }: { attempt: ConflictResolution; accept: AcceptTarget | null }) {
  const { t } = useTranslation()
  const look = statusLook(LOOKS, attempt.status)
  const observed = attempt.observed
  const needsPerson = attempt.status === 'needs_person'
  return (
    <li className="space-y-1.5 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge icon={look.icon} tone={look.tone}
          label={t(`conflictResolution.status.${attempt.status}`, { defaultValue: attempt.status })} />
        <span className="text-fg">{attempt.resolver}</span>
        {attempt.branch && <code className="font-mono text-fg-muted">{attempt.branch}</code>}
        {attempt.task_id != null && <span className="text-fg-muted">#{attempt.task_id}</span>}
      </div>
      {(attempt.files?.length ?? 0) > 0 && (
        <p className="text-fg-muted">
          {t('conflictResolution.files')}: {attempt.files?.map(f => <code key={f} className="mr-1 font-mono">{f}</code>)}
        </p>
      )}
      {attempt.reason && (
        <p className="text-fg-muted">
          <span className="font-medium text-fg">{t('conflictResolution.reason')}</span> {attempt.reason}
        </p>
      )}
      {needsPerson && attempt.claim && observed ? (
        <div className="grid gap-2 md:grid-cols-2">
          <Claim claim={attempt.claim} open />
          <Observed observed={observed} />
        </div>
      ) : (
        <>
          {attempt.claim && <Claim claim={attempt.claim} />}
          {observed ? <Observed observed={observed} /> : <p className="text-meta">{t('conflictResolution.notChecked')}</p>}
        </>
      )}
      {attempt.accepted && <Acceptance accepted={attempt.accepted} />}
      {accept && <ResolutionAccept {...accept} claim={attempt.claim} accepted={attempt.accepted} />}
    </li>
  )
}

/** Whether a Manager may accept *attempt* now: held, on the latest integration, which still waits on its conflict. */
function acceptable(all: IntegrationHistoryEntry[], row: IntegrationHistoryEntry, attempt: ConflictResolution): boolean {
  return all[0] === row && row.status === 'conflict' && attempt.status === 'needs_person'
    && attempt.accepted?.status !== 'committed' && Boolean(attempt.claim) && !attempt.claim?.truncated
}

/** The attempts recorded across the plan's integrations; nothing when there is none. */
export function IntegrationResolutions({ history, sprintId, canAccept = false }: {
  history: IntegrationHistoryEntry[] | undefined; sprintId?: number; canAccept?: boolean
}) {
  const { t } = useTranslation()
  const all = history ?? []
  const rows = all.filter(row => (row.resolutions?.length ?? 0) > 0)
  if (rows.length === 0) return null
  return (
    <section aria-label={t('conflictResolution.title')} className="space-y-2 text-xs">
      <h4 className="font-medium text-fg">{t('conflictResolution.title')}</h4>
      <p className="text-meta">{t('conflictResolution.claimNote')}</p>
      {rows.map(row => {
        const checked = checksFor(all, row)
        return (
        <div key={row.id} className="rounded-md border border-surface-700">
          <p className="border-b border-surface-700 px-3 py-1.5 text-fg-muted">
            {t('conflictResolution.onIntegration', {
              id: row.id,
              status: t(`integrationReview.status.${row.status}`, { defaultValue: row.status }),
            })}
          </p>
          <ol className="data-list">
            {(row.resolutions ?? []).map((attempt, index) => ({ attempt, index })).reverse().map(({ attempt, index }) => (
              <Attempt key={index} attempt={attempt}
                accept={canAccept && sprintId !== undefined && acceptable(all, row, attempt) ? { sprintId, integrationId: row.id, index } : null} />
            ))}
          </ol>
          {checked !== null && <MergedChecks entry={checked} />}
        </div>
        )
      })}
    </section>
  )
}
