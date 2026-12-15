import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, Archive, Bot, Check, CircleCheck, CircleHelp, Download, FileCheck, Flag, Gauge, PenLine, RotateCcw, Undo2, X, type LucideIcon } from 'lucide-react'
import { useCompanyStandards, useStandardsAction, useStandardsVersion, useStandardsVersions } from '../hooks/useCompanyStandards'
import { errorDetail, type CompanyStandard, type StandardsMeasurement, type StandardsVersion } from '../services/api'
import { LoadError, LoadingLine, Panel, Spinner, StatusBadge, type StatusTone } from './ui'

/** A version's status as an icon and a word: never the colour alone. */
const STATUS_LOOK: Record<StandardsVersion['status'], { icon: LucideIcon; tone: StatusTone }> = {
  draft: { icon: PenLine, tone: 'info' },
  active: { icon: CircleCheck, tone: 'success' },
  superseded: { icon: Archive, tone: 'neutral' },
  reverted: { icon: RotateCcw, tone: 'danger' },
  rejected: { icon: X, tone: 'neutral' },
}
const ORIGIN_ICON: Record<StandardsVersion['origin'], LucideIcon> = {
  import: Download,
  agent: Bot,
  revert: Undo2,
  every_delivery: Archive,
}

const short = (value: string | null | undefined) => (value ?? '').slice(0, 12)
const percent = (value: number) => `${Math.round(value * 100)}%`

/**
 * The company's own standards beside the catalogue (issue #700): the version
 * in force with what the platform measured of it, the drafts waiting for an
 * Owner (a person's import, the ScrumMaster's proposal, the platform's revert
 * of a flagged version, the every-delivery migration), and the history. A
 * Manager imports; only a signed-in Owner activates, rejects, deactivates or
 * sets the tolerance, and the backend enforces it. An agent's reason is shown
 * apart, labelled as a claim.
 */
export function CompanyStandardsPanel({ companyId, role }: { companyId: number; role: string | null }) {
  const { t } = useTranslation()
  const state = useCompanyStandards(companyId)
  const versions = useStandardsVersions(companyId)
  const action = useStandardsAction(companyId)
  const isOwner = role === 'Owner'
  const canImport = isOwner || role === 'Manager'
  const inForce = state.data?.in_force ?? null
  const all = versions.data?.versions ?? []
  const drafts = all.filter(v => v.status === 'draft')
  const history = all.filter(v => v.status !== 'draft' && v.status !== 'active')
  const everyDelivery = state.data?.every_delivery

  return (
    <Panel title={<span className="inline-flex items-center gap-2"><FileCheck size={14} className="text-accent" aria-hidden="true" />{t('companyStandards.title')}</span>}>
      <div className="space-y-3 p-3">
        <p className="text-meta max-w-prose">{t('companyStandards.subtitle')}</p>
        {canImport && (
          <button type="button" className="btn-tool" disabled={action.isPending} onClick={() => action.mutate({ kind: 'import' })}>
            {action.isPending ? <Spinner /> : <Download size={13} aria-hidden="true" />}{t('companyStandards.import')}
          </button>
        )}
        {action.isError && <p role="alert" className="text-xs text-danger">{t('companyStandards.actionError', { message: errorDetail(action.error) })}</p>}
        {state.isLoading && <LoadingLine>{t('companyStandards.loading')}</LoadingLine>}
        {state.isError && <LoadError onRetry={() => state.refetch()}>{t('companyStandards.loadError', { message: errorDetail(state.error) })}</LoadError>}

        <section aria-labelledby="standards-in-force">
          <h3 id="standards-in-force" className="text-xs font-semibold uppercase tracking-wider text-fg-muted">{t('companyStandards.inForce')}</h3>
          {state.data && !inForce && <p className="mt-1 text-sm text-fg-muted">{t('companyStandards.none')}</p>}
          {inForce && (
            <div className="mt-1 space-y-2">
              <VersionLine version={inForce} />
              {inForce.result === 'flagged' && (
                <p role="status" className="flex items-start gap-1.5 text-xs text-warning">
                  <Flag size={12} aria-hidden="true" className="mt-0.5 flex-shrink-0" />
                  {t('companyStandards.flagged', { reasons: (inForce.measurement?.reasons ?? []).join('; ') })}
                </p>
              )}
              <Measurement measurement={inForce.measurement} />
              <StandardList standards={inForce.standards ?? []} />
              {isOwner && (
                <button type="button" className="btn-tool" disabled={action.isPending} onClick={() => action.mutate({ kind: 'deactivate' })}>
                  <X size={13} aria-hidden="true" />{t('companyStandards.deactivate')}
                </button>
              )}
            </div>
          )}
        </section>

        {everyDelivery && everyDelivery.commands.length > 0 && (
          <p className="flex flex-wrap items-start gap-1.5 rounded-md border border-warning/40 bg-warning-subtle p-2 text-xs text-warning">
            <AlertTriangle size={12} aria-hidden="true" className="mt-0.5 flex-shrink-0" />
            <span className="max-w-prose">{t('companyStandards.everyDelivery', { count: everyDelivery.commands.length })}</span>
            {canImport && !everyDelivery.migrated && (
              <button type="button" className="btn-tool" disabled={action.isPending} onClick={() => action.mutate({ kind: 'migrate' })}>
                {t('companyStandards.migrate')}
              </button>
            )}
          </p>
        )}

        <section aria-labelledby="standards-drafts">
          <h3 id="standards-drafts" className="text-xs font-semibold uppercase tracking-wider text-fg-muted">{t('companyStandards.drafts')}</h3>
          {versions.data && drafts.length === 0 && <p className="mt-1 text-sm text-fg-muted">{t('companyStandards.noDrafts')}</p>}
          <ul className="data-list">
            {drafts.map(draft => <DraftRow key={draft.version} companyId={companyId} draft={draft} isOwner={isOwner} action={action} />)}
          </ul>
        </section>

        {isOwner && state.data && (
          // Remounted when the company or its saved tolerance changes, so the field never shows a stale value.
          <Tolerance key={`${companyId}:${state.data.measuring.company_tolerance ?? 'default'}`} measuring={state.data.measuring} action={action} />
        )}

        {history.length > 0 && (
          <section aria-labelledby="standards-history">
            <h3 id="standards-history" className="text-xs font-semibold uppercase tracking-wider text-fg-muted">{t('companyStandards.history')}</h3>
            <ul className="data-list">
              {history.map(v => <li key={v.version} className="data-row"><VersionLine version={v} /></li>)}
            </ul>
          </section>
        )}
      </div>
    </Panel>
  )
}

function VersionLine({ version }: { version: StandardsVersion }) {
  const { t } = useTranslation()
  const look = STATUS_LOOK[version.status] ?? { icon: CircleHelp, tone: 'neutral' as const }
  const OriginIcon = ORIGIN_ICON[version.origin] ?? Download
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <span className="font-semibold text-fg">{t('companyStandards.version', { version: version.version })}</span>
      <StatusBadge icon={look.icon} tone={look.tone} label={t(`companyStandards.status.${version.status}`)} />
      <span className="chip inline-flex items-center gap-1"><OriginIcon size={11} aria-hidden="true" />{t(`companyStandards.origin.${version.origin}`)}</span>
      {version.result && <span className="chip">{t(`companyStandards.result.${version.result}`, { defaultValue: version.result })}</span>}
      <span className="text-meta tabular-nums">
        {t('companyStandards.hashes', { sha: short(version.sha256), commit: short(version.source_commit) })}
        {version.activated_by && ` · ${t('companyStandards.activatedBy', { who: version.activated_by })}`}
        {version.ended_by && ` · ${t('companyStandards.endedBy', { who: version.ended_by })}`}
      </span>
    </div>
  )
}

/** What the platform measured of the version in force: observations, never an agent's report. */
function Measurement({ measurement }: { measurement: StandardsMeasurement | null }) {
  const { t } = useTranslation()
  if (!measurement) return <p className="text-meta">{t('companyStandards.notMeasured')}</p>
  return (
    <p className="flex items-start gap-1.5 text-xs tabular-nums text-fg-muted">
      <Gauge size={12} aria-hidden="true" className="mt-0.5 flex-shrink-0" />
      <span>
        {t('companyStandards.measured', {
          deliveries: measurement.deliveries,
          unverifiable: percent(measurement.unverifiable_share),
          tolerance: percent(measurement.unverifiable_tolerance),
          min: measurement.min_deliveries,
          findings: measurement.standard_findings_per_delivery,
        })}
        {measurement.pinned && ` ${t('companyStandards.blocked', { blocked: percent(measurement.pinned.blocked_rate), tasks: measurement.pinned.tasks })}`}
        <Information measurement={measurement} />
      </span>
    </p>
  )
}

/**
 * The numbers that never flag a version (design §8): rework, the pinned tasks
 * claimed delivered and not verified, and each standard's refutations.
 */
function Information({ measurement }: { measurement: StandardsMeasurement }) {
  const { t } = useTranslation()
  const refutations = Object.entries(measurement.refutations ?? {}).sort(([a], [b]) => a.localeCompare(b))
  const pinned = measurement.pinned
  return (
    <span className="block">
      {t('companyStandards.information')}
      {pinned && ` ${t('companyStandards.rework', { rework: pinned.rework_per_task })}`}
      {pinned?.claim_gap_rate != null && ` ${t('companyStandards.claimGap', { gap: percent(pinned.claim_gap_rate) })}`}
      {' '}
      {refutations.length === 0
        ? t('companyStandards.noRefutations')
        : t('companyStandards.refutations', { list: refutations.map(([id, count]) => `${id} ${count}`).join(', ') })}
    </span>
  )
}

function StandardList({ standards }: { standards: CompanyStandard[] }) {
  const { t } = useTranslation()
  if (standards.length === 0) return null
  return (
    <ul className="data-list">
      {standards.map(standard => (
        <li key={standard.id} className="data-row text-sm text-fg">
          <div className="flex flex-wrap items-center gap-2">
            <code className="rounded-md bg-neutral-subtle px-1.5 py-0.5 font-mono text-xs text-accent">{standard.id}</code>
            <span className="font-semibold text-fg">{standard.title}</span>
            <span className="chip">{t(`companyStandards.kind.${standard.kind}`)}</span>
            <span className="chip">{t(`companyStandards.severity.${standard.severity}`)}</span>
          </div>
          <p className="mt-1 max-w-prose text-xs leading-relaxed text-fg-muted">{standard.rule}</p>
          {standard.command && <p className="mt-0.5 font-mono text-xs text-fg-muted">{standard.folder ? `${standard.folder}/ ` : ''}{standard.command}</p>}
          {(standard.guards ?? []).length > 0 && (
            <p className="mt-0.5 text-xs text-fg-muted">
              {t('companyStandards.guards', { paths: (standard.guards ?? []).map(g => g.exclude.length ? `${g.path} (−${g.exclude.join(', ')})` : g.path).join(', ') })}
            </p>
          )}
          {(standard.paths ?? []).length > 0 && (
            <p className="mt-0.5 text-xs text-fg-muted">{t('companyStandards.paths', { paths: (standard.paths ?? []).join(', ') })}</p>
          )}
        </li>
      ))}
    </ul>
  )
}

function DraftRow({ companyId, draft, isOwner, action }: { companyId: number; draft: StandardsVersion; isOwner: boolean; action: ReturnType<typeof useStandardsAction> }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  // The full, immutable draft: what an Owner reviews before putting it in force (threat model T1).
  const full = useStandardsVersion(companyId, draft.version)
  const reviewed = full.isSuccess && full.data.sha256 === draft.sha256
  const blocked = draft.refusals.length > 0 || !reviewed
  return (
    <li className="data-row space-y-1.5 py-3">
      <VersionLine version={draft} />
      {draft.origin === 'revert' && draft.reverts_version !== null && (
        <p className="text-xs text-fg">{t('companyStandards.revertOf', { version: draft.reverts_version })}</p>
      )}
      {draft.origin_claim && (
        <p className="max-w-prose text-xs text-fg-muted">{t('companyStandards.claim', { why: draft.origin_claim })}</p>
      )}
      {draft.fails_on_source.length > 0 && (
        <p className="text-xs text-warning">{t('companyStandards.failsOnSource', { ids: draft.fails_on_source.join(', ') })}</p>
      )}
      {full.isLoading && <LoadingLine>{t('companyStandards.loadingDraft')}</LoadingLine>}
      {full.isError && <p role="alert" className="text-xs text-danger">{t('companyStandards.draftError', { message: errorDetail(full.error) })}</p>}
      {reviewed && <StandardList standards={full.data.standards ?? []} />}
      {draft.refusals.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-danger" aria-label={t('companyStandards.refusals')}>
          {draft.refusals.map((r, i) => <li key={i}>{r.standard ? `${r.standard}: ` : ''}{r.message}</li>)}
        </ul>
      )}
      {isOwner && (
        <div className="flex flex-wrap items-end gap-2 pt-1">
          <label className="block">
            <span className="input-label">{t('companyStandards.singleOwnerReason')}</span>
            <input value={reason} onChange={e => setReason(e.target.value)} maxLength={500} className="input w-64" />
          </label>
          <button type="button" className="btn btn-primary btn-sm" disabled={action.isPending || blocked}
            onClick={() => action.mutate({ kind: 'activate', version: draft.version, reason: reason.trim() || undefined })}>
            <Check size={14} aria-hidden="true" />{t('companyStandards.activate')}
          </button>
          <button type="button" className="btn-tool" disabled={action.isPending}
            onClick={() => action.mutate({ kind: 'reject', version: draft.version })}>
            <X size={13} aria-hidden="true" />{t('companyStandards.reject')}
          </button>
        </div>
      )}
    </li>
  )
}

function Tolerance({ measuring, action }: { measuring: NonNullable<ReturnType<typeof useCompanyStandards>['data']>['measuring']; action: ReturnType<typeof useStandardsAction> }) {
  const { t } = useTranslation()
  const [value, setValue] = useState(String(Math.round(measuring.unverifiable_tolerance * 100)))
  const [low, high] = measuring.tolerance_range
  return (
    <form className="flex flex-wrap items-end gap-2" onSubmit={e => { e.preventDefault(); action.mutate({ kind: 'tolerance', value: Number(value) / 100 }) }}>
      <label className="block">
        <span className="input-label">{t('companyStandards.tolerance', { min: measuring.min_deliveries })}</span>
        <input type="number" min={Math.round(low * 100)} max={Math.round(high * 100)} step={1} value={value}
          onChange={e => setValue(e.target.value)} className="input w-24" />
      </label>
      <button type="submit" className="btn-tool" disabled={action.isPending}>{t('companyStandards.saveTolerance')}</button>
      {measuring.company_tolerance !== null && (
        <button type="button" className="btn-tool" disabled={action.isPending} onClick={() => action.mutate({ kind: 'tolerance', value: null })}>
          {t('companyStandards.defaultTolerance', { value: percent(measuring.default_tolerance) })}
        </button>
      )}
    </form>
  )
}
