/**
 * Sprint Overview — the default tab of a sprint page (`/sprints/:id`).
 *
 * Layout: KPI strip → alert banner → main grid (sprint card + agent roster) → quick launch.
 * It grows with the screen (issue #780, REQ-3): the KPI strip shows every figure in
 * one row from Tailwind's 2xl (1536px), and the main grid goes from three columns at
 * lg to four at 2xl. Its root is the page container (page-container, REQ-3.2): it sets
 * no max-w-* of its own, leaving the named width to the shared .page-container rule.
 * Scope: read-only overview + sprint launch. Heavy state lives in stores/queries.
 * Navigation (tabs, breadcrumb, shell status) belongs to the sprint page and the
 * app shell, so nothing here repeats it. Styled with the design system
 * (docs/contexts/frontend.md, "Design system").
 */

import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import {
  Activity, AlertTriangle, Bot, CheckCircle2, ChevronRight, CircleCheck, CircleDashed,
  CircleDot, Cpu, Hourglass, Layers, Loader2, Moon, Settings2,
  SplitSquareVertical, Target, Zap,
} from 'lucide-react'
import { useAppStore } from '../store/useAppStore'
import { useAgentStore } from '../store/agentStore'
import { useSprintBoard, useAnalyticsSummary, useQuotas } from '../hooks/useQueries'
import { QuickLaunch, ROLE_DISPLAY, SCOPE_META } from '../components/QuickLaunch'
import { SprintHealthChart } from '../components/SprintHealthChart'
import { readHealth, type HealthState } from '../lib/sprintHealth'
import { CountPill, EmptyState, Panel, SprintStatusBadge, StatusBadge } from '../components/ui'

// The number of KPI cards the strip renders; its 2xl column count is kept equal
// to this so every figure sits in one row on a wide screen (REQ-3).
export const KPI_COUNT = 5

// ── Atoms ─────────────────────────────────────────────────────────────────────

const KPI_TONES = {
  neutral: { value: 'text-fg', icon: 'text-fg-muted' },
  accent: { value: 'text-accent', icon: 'text-accent' },
  warn: { value: 'text-warning', icon: 'text-warning' },
}

/** One figure of the KPI strip: a label, the number in tabular figures, and a line saying what it means. */
/** The health's words in a KPI card, short enough for its one line (the chart says them in full). */
const KPI_HEALTH_KEY: Record<HealthState, string> = { noTasks: 'noTasks', blocked: 'blockedShort', nothingDone: 'nothingDone', onTrack: 'onTrackShort' }

function KpiCard({
  icon: Icon, label, value, sub, title, accent = false, warn = false,
}: {
  icon: typeof Activity
  label: string
  value: string | number
  sub?: string
  /** What the figure is made of, on hover. */
  title?: string
  accent?: boolean
  warn?: boolean
}) {
  const tone = KPI_TONES[warn ? 'warn' : accent ? 'accent' : 'neutral']
  return (
    <div title={title} className={`panel px-3 py-2.5 ${warn ? 'border-warning/40' : ''}`}>
      <p className="text-meta flex items-center gap-1.5 font-medium">
        <Icon size={12} aria-hidden="true" className={`flex-shrink-0 ${tone.icon}`} />
        <span className="truncate">{label}</span>
      </p>
      <p className={`mt-1 text-lg font-semibold leading-tight tabular-nums ${tone.value}`}>{value}</p>
      {sub && <p className="text-meta mt-0.5 truncate">{sub}</p>}
    </div>
  )
}

function ScopeBadge({ scope }: { scope?: string }) {
  const { t } = useTranslation()
  const scopeKey = scope && SCOPE_META[scope] ? scope : 'M'
  const meta = SCOPE_META[scopeKey]
  return (
    <span className="chip flex-shrink-0 gap-1">
      <Layers size={10} aria-hidden="true" />
      {t(`dashboard.scope.${scopeKey}.label`, { defaultValue: meta.label })}
    </span>
  )
}

function ProgressBar({ done, total }: { done: number; total: number }) {
  const { t } = useTranslation()
  const pct = total > 0 ? Math.round((done / total) * 100) : 0
  return (
    <div>
      <div className="text-meta mb-1 flex justify-between tabular-nums">
        <span>{t('dashboard.tasksDone', { defaultValue: '{{done}} of {{total}} tasks done', done, total })}</span>
        <span className="tabular-nums">{pct}%</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-surface-700" aria-hidden="true">
        <div
          className="h-full rounded-full bg-accent-emphasis transition-all duration-500 motion-reduce:transition-none"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  )
}

// ── Needs Split Alert ──────────────────────────────────────────────────────────

function NeedsSplitAlert({ sprintId, sprintName }: { sprintId: number; sprintName: string }) {
  const { t } = useTranslation()
  return (
    <div className="alert-warning items-center py-3 animate-fade-in motion-reduce:animate-none">
      <SplitSquareVertical size={16} aria-hidden="true" className="flex-shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-warning">{t('dashboard.needsSplit', { defaultValue: 'Sprint needs splitting' })}</p>
        <p className="mt-0.5 text-xs text-warning">
          <strong className="font-medium text-warning">{sprintName}</strong> {t('dashboard.needsSplitDesc', { defaultValue: 'This sprint exceeded agent capacity. Split it into smaller scopes.' })}
        </p>
      </div>
      <Link to={`/sprints/${sprintId}/live`} className="btn-tool flex-shrink-0 text-warning hover:text-warning">
        {t('dashboard.review', { defaultValue: 'Review' })} <ChevronRight size={12} aria-hidden="true" />
      </Link>
    </div>
  )
}

/** An agent's state as an icon with a spoken name, never a coloured dot alone. */
function AgentState({ fsmState }: { fsmState: string }) {
  const { t } = useTranslation()
  const state = fsmState === 'active' || fsmState === 'error' || fsmState === 'waiting' ? fsmState : 'idle'
  const label = t(`dashboard.agentState.${state}`)
  const Icon = state === 'active' ? Loader2 : state === 'error' ? AlertTriangle : state === 'waiting' ? Hourglass : Moon
  const tone = state === 'active' ? 'text-success animate-spin motion-reduce:animate-none'
    : state === 'error' ? 'text-danger'
    : state === 'waiting' ? 'text-accent' : 'text-fg-muted'
  return (
    <span role="img" aria-label={label} title={label} className="flex-shrink-0">
      <Icon size={12} aria-hidden="true" className={tone} />
    </span>
  )
}

function AgentRow({ role, fsmState, activity }: { role: string; fsmState: string; activity: string }) {
  const { t } = useTranslation()
  const meta = ROLE_DISPLAY[role] ?? { label: role, initials: role.slice(0, 2).toUpperCase(), color: 'text-fg', bg: 'bg-neutral-emphasis' }

  return (
    <li className="data-row flex items-center gap-2.5 py-2">
      <div aria-hidden="true" className={`flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-md text-xs font-bold text-fg-on-emphasis ${meta.bg}`}>
        {ROLE_DISPLAY[role] ? t(`dashboard.roles.${role}.initials`, { defaultValue: meta.initials }) : meta.initials}
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-xs font-medium text-fg">{ROLE_DISPLAY[role] ? t(`dashboard.roles.${role}.label`, { defaultValue: meta.label }) : meta.label}</p>
        {activity ? (
          <p className="text-meta truncate">{activity}</p>
        ) : (
          <p className="text-meta italic">{t('dashboard.idle', { defaultValue: 'idle' })}</p>
        )}
      </div>
      <AgentState fsmState={fsmState} />
    </li>
  )
}

// ── Sprint Card ───────────────────────────────────────────────────────────────

const COUNT_TONES = {
  inProgress: 'text-accent',
  blocked: 'text-danger',
  done: 'text-success',
}

function SprintCard({
  sprint, columns, total,
}: {
  sprint: any; columns: Record<string, any[]>; total: number
}) {
  const { t }   = useTranslation()
  const done    = columns.done?.length ?? 0
  const blocked = columns.blocked?.length ?? 0
  const inProg  = columns.in_progress?.length ?? 0

  return (
    <Panel title={sprint.sprint_name} headingLevel={3}
      actions={<SprintStatusBadge status={sprint.status ?? 'active'} integrationState={sprint.integration_state} />}>
      <div className="space-y-3 p-3">
        <div className="flex min-w-0 items-center gap-2">
          <ScopeBadge scope={sprint.scope_size} />
          {sprint.goal && (
            <p className="truncate text-xs text-fg-muted">{sprint.goal}</p>
          )}
        </div>
        <ProgressBar done={done} total={total} />

        <dl className="grid grid-cols-3 gap-2">
          {[
            { label: t('dashboard.inProgress', { defaultValue: 'In Progress' }), count: inProg, tone: COUNT_TONES.inProgress },
            { label: t('dashboard.blocked', { defaultValue: 'Blocked' }), count: blocked, tone: COUNT_TONES.blocked },
            { label: t('dashboard.done', { defaultValue: 'Done' }), count: done, tone: COUNT_TONES.done },
          ].map(({ label, count, tone }) => (
            <div key={label} className="flex flex-col-reverse rounded-md border border-surface-700 bg-surface-950/40 px-2 py-1.5 text-center">
              <dt className="text-meta">{label}</dt>
              <dd className={`text-md font-semibold tabular-nums ${tone}`}>{count}</dd>
            </div>
          ))}
        </dl>
      </div>
    </Panel>
  )
}

function QuotaWidget({ companyId }: { companyId: number | null }) {
  const { t } = useTranslation()
  const { data } = useQuotas(companyId)
  const quotas = Array.isArray(data) ? data : []
  const totalUsed = quotas.reduce((s: number, q: any) => s + (q.token_quota_used || 0), 0)
  const totalLimit = quotas.reduce((s: number, q: any) => s + (q.token_quota_limit || 0), 0)
  if (!totalLimit) return null
  const pct = Math.min(100, Math.round((totalUsed / totalLimit) * 100))
  const color = pct >= 90 ? 'text-danger' : pct >= 70 ? 'text-warning' : 'text-success'
  return (
    <div className="flex h-8 items-center gap-1.5 rounded-md border border-surface-700 bg-surface-900 px-2.5 text-xs font-medium tabular-nums text-fg">
      <Zap size={12} aria-hidden="true" className={color} />
      <span>{t('dashboard.tokenUsage', { used: totalUsed.toLocaleString(), limit: totalLimit.toLocaleString(), defaultValue: '{{used}} / {{limit}} tokens' })}</span>
      <span className={color}>({pct}%)</span>
    </div>
  )
}

// ── Sprint Overview ───────────────────────────────────────────────────────────

export default function SprintOverview({ sprintId }: { sprintId: number | null }) {
  const { t } = useTranslation()
  const { setActiveSprint, companyId } = useAppStore()
  const { data: board, isLoading: boardLoading } = useSprintBoard(sprintId)
  const { data: analytics } = useAnalyticsSummary(sprintId)
  const { data: quotaData } = useQuotas(companyId)
  const connectToSprintStream = useAgentStore(s => s.connect)
  const disconnectFromSprintStream = useAgentStore(s => s.disconnect)
  const agentStates = useAgentStore(s => s.agentStates)
  const isSSEConnected = useAgentStore(s => s.isConnected)

  useEffect(() => {
    if (!sprintId) return
    connectToSprintStream(String(sprintId))
    return () => {
      disconnectFromSprintStream()
    }
  }, [sprintId, connectToSprintStream, disconnectFromSprintStream])

  const sprint  = board?.sprint
  const columns = board?.columns ?? {}
  const total   = board?.total ?? 0
  const done    = columns.done?.length ?? 0
  const blocked = columns.blocked?.length ?? 0
  const inProg  = columns.in_progress?.length ?? 0

  const healthScore    = analytics?.health_score ?? null
  const health         = readHealth({ total, done, blocked })
  const needsSplit     = sprint?.status === 'needs_split'

  // An agent works only while its sprint runs (docs/contexts/frontend.md, the
  // "working" status): a stream event of a closed sprint never shows as work.
  const running           = sprint?.status === 'active' || sprint?.status === 'needs_split'
  const activeAgentCount  = running ? Object.values(agentStates).filter(a => a.fsmState === 'active').length : 0
  const visibleAgents     = Object.entries(agentStates)
  const hasAgents         = visibleAgents.length > 0

  return (
    <div data-testid="dashboard" className="page-container min-w-0 space-y-4 px-0 pt-0 pb-0 sm:px-0 lg:px-0">

      {/* ── Overview header ───────────────────────────────────────── */}
      {/* The sprint page's header already names the sprint: no second title here. */}
      <div className="flex justify-end empty:hidden">
        <QuotaWidget companyId={companyId} />
      </div>

      {/* ── Quota alert ────────────────────────────────────────────── */}
      {Array.isArray(quotaData) && quotaData.some((q: any) => q.limit > 0 && (q.used / q.limit) >= 0.8) && (
        <div className="alert-warning items-center py-2.5">
          <AlertTriangle size={15} aria-hidden="true" className="flex-shrink-0" />
          <span className="text-sm">{t('dashboard.quotaAlert', { defaultValue: 'Token quota is above 80% for one or more business units. Consider resetting or increasing limits.' })}</span>
          <Link to="/company/quotas" className="ml-auto flex-shrink-0 text-xs text-warning underline hover:text-warning">{t('dashboard.manageQuotas', { defaultValue: 'Manage quotas' })}</Link>
        </div>
      )}

      {/* ── KPI strip ───────────────────────────────────────────────
          Two columns on a phone, five from lg, and every figure in one row
          from 2xl: its 2xl column count equals the number of KPI cards. */}
      <div data-testid="kpi-strip" className="grid grid-cols-2 gap-2 lg:grid-cols-5 2xl:grid-cols-5">
        <KpiCard
          icon={Target}
          label={t('dashboard.sprintTasks', { defaultValue: 'Sprint Tasks' })}
          value={total}
          sub={sprint ? sprint.sprint_name : t('dashboard.noActiveSprint', { defaultValue: 'No active sprint' })}
        />
        <KpiCard
          icon={CheckCircle2}
          label={t('dashboard.completed', { defaultValue: 'Completed' })}
          value={done}
          sub={total > 0 ? t('dashboard.percentDone', { defaultValue: '{{percent}}% done', percent: Math.round((done / total) * 100) }) : '—'}
          accent
        />
        <KpiCard
          icon={CircleDot}
          label={t('dashboard.blocked', { defaultValue: 'Blocked' })}
          value={blocked}
          sub={blocked > 0 ? t('dashboard.needsAttention', { defaultValue: 'Needs attention' }) : t('dashboard.clear', { defaultValue: 'Clear' })}
          warn={blocked > 0}
        />
        <KpiCard
          icon={Bot}
          label={t('dashboard.agentsWorking', { defaultValue: 'Agents Working' })}
          value={activeAgentCount}
          sub={!running
            ? t('dashboard.sprintNotRunning', { defaultValue: 'The sprint is not running' })
            : isSSEConnected ? t('dashboard.streamConnected', { defaultValue: 'Live stream connected' }) : t('dashboard.disconnected', { defaultValue: 'Disconnected' })}
          accent={activeAgentCount > 0}
        />
        <KpiCard
          icon={Zap}
          label={t('dashboard.healthScore', { defaultValue: 'Health Score' })}
          value={healthScore !== null ? `${healthScore}` : '—'}
          // The words come from the board's counts, not from the number:
          // half the tasks blocked still scores 80 (lib/sprintHealth.ts).
          sub={healthScore !== null
            ? t(`dashboard.health.${KPI_HEALTH_KEY[health.state]}`, { count: blocked, total })
            : t('dashboard.noHealthData', { defaultValue: 'No data yet' })}
          title={healthScore !== null ? t('dashboard.health.inputs', { blocked, total, done }) : undefined}
          accent={healthScore !== null && health.tone === 'accent'}
          warn={healthScore !== null && health.tone === 'warn'}
        />
      </div>

      {/* ── Needs Split alert ─────────────────────────────────────── */}
      {needsSplit && sprint && sprintId && (
        <NeedsSplitAlert sprintId={sprintId} sprintName={sprint.sprint_name} />
      )}

      {/* ── Main grid ───────────────────────────────────────────────
          One column on a phone, three from lg, four from 2xl. The sprint
          card keeps two of them; from 2xl the roster and the system panel
          take one column each, so the fourth column is never left empty. */}
      <div data-testid="main-grid" className="grid grid-cols-1 gap-4 lg:grid-cols-3 2xl:grid-cols-4">

        {/* Sprint card — takes 2 cols */}
        <div className="space-y-4 lg:col-span-2">
          {boardLoading ? (
            <div role="status" className="panel flex items-center justify-center gap-2 p-6 text-xs text-fg-muted">
              <Loader2 size={15} aria-hidden="true" className="animate-spin text-accent motion-reduce:animate-none" />
              {t('dashboard.loadingSprint', { defaultValue: 'Loading sprint data...' })}
            </div>
          ) : sprint && sprintId ? (
            <>
              <SprintCard sprint={sprint} columns={columns} total={total} />
              <SprintHealthChart
                total={total}
                done={done}
                inProgress={inProg}
                blocked={blocked}
                healthScore={healthScore}
              />
            </>
          ) : (
            <EmptyState icon={Cpu} dashed
              title={t('dashboard.noActiveSprint', { defaultValue: 'No active sprint' })}
              description={t('dashboard.launchHint', { defaultValue: 'Launch a sprint below to start working with your agents' })} />
          )}

          {/* Quick launch */}
          <QuickLaunch onSuccess={id => setActiveSprint(id)} />
        </div>

        {/* Right column: agent roster + system status, side by side from 2xl */}
        <div data-testid="side-column" className="space-y-4 2xl:col-span-2 2xl:grid 2xl:grid-cols-2 2xl:items-start 2xl:gap-4 2xl:space-y-0">
          <Panel headingLevel={3}
            title={<span className="flex items-center gap-1.5"><Bot size={13} aria-hidden="true" className="text-accent" />{t('dashboard.agentRoster', { defaultValue: 'Agent Roster' })}</span>}
            count={hasAgents
              ? <CountPill count={visibleAgents.length} label={t('dashboard.agentCount', { defaultValue: '{{count}} agents', count: visibleAgents.length })} />
              : undefined}>
            {hasAgents ? (
              <ul className="data-list">
                {visibleAgents.map(([role, state]) => (
                  <AgentRow
                    key={role}
                    role={role}
                    fsmState={running || state.fsmState !== 'active' ? state.fsmState : 'idle'}
                    activity={state.currentActivity}
                  />
                ))}
              </ul>
            ) : (
              <div className="px-3 py-4 text-center">
                <p className="text-xs text-fg">{t('dashboard.noAgents', { defaultValue: 'No agents seen yet.' })}</p>
                <p className="text-meta mt-0.5">{t('dashboard.activateAgents', { defaultValue: 'Launch a sprint to activate agents.' })}</p>
              </div>
            )}
            <div className="border-t border-surface-700 px-1.5 py-1.5">
              <Link to="/agents" className="btn-tool text-accent hover:text-accent">
                <Settings2 size={12} aria-hidden="true" />
                {t('dashboard.manageAgents', { defaultValue: 'Manage agents' })} <ChevronRight size={12} aria-hidden="true" />
              </Link>
            </div>
          </Panel>

          <Panel headingLevel={3} title={t('dashboard.system', { defaultValue: 'System' })}>
            <ul className="data-list">
              {[
                { label: t('dashboard.agentStream', { defaultValue: 'Agent Stream' }), ok: isSSEConnected },
              ].map(({ label, ok }) => (
                <li key={label} className="data-row flex items-center justify-between gap-2 py-2">
                  <span className="text-xs text-fg">{label}</span>
                  <StatusBadge icon={ok ? CircleCheck : CircleDashed} tone={ok ? 'success' : 'neutral'}
                    label={ok ? t('dashboard.online', { defaultValue: 'Online' }) : t('dashboard.offline', { defaultValue: 'Offline' })} />
                </li>
              ))}
            </ul>
          </Panel>
        </div>
      </div>
    </div>
  )
}
