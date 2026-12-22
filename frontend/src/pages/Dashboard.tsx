/**
 * Sprint Overview — the default tab of a sprint page (`/sprints/:id`).
 *
 * In order of importance: what needs a person, how far the sprint is (each
 * count once), then who works on it. What the sprint page adds goes in
 * `children` (under the progress), `team` and `autonomy` (around the agents).
 * It grows with the screen (issue #780, REQ-3): three columns at lg, four at
 * 2xl. Its root is the page container (page-container, REQ-3.2): it sets no
 * max-w-* of its own, leaving the named width to the shared rule.
 * The sprint page's header names the sprint, its status, goal and dates, so
 * nothing here repeats them. The planner shows only without a sprint: one that
 * exists is started from its banner, and the next one is planned on the
 * Sprints page. Styled with the design system (docs/contexts/frontend.md).
 */

import { useEffect, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { AlertTriangle, ChevronRight, CircleDashed, Cpu, Hourglass, Loader2, Moon, Settings2, SplitSquareVertical, Zap } from 'lucide-react'
import { useAppStore } from '../store/useAppStore'
import { useAgentStore, type AgentLiveState } from '../store/agentStore'
import { useSprintBoard, useAnalyticsSummary, useQuotas } from '../hooks/useQueries'
import { QuickLaunch } from '../components/QuickLaunch'
import { SprintHealthChart } from '../components/SprintHealthChart'
import { SprintNeedsPerson } from '../components/SprintNeedsPerson'
import { getAgent, type AgentIdentity } from '../components/glassroom/identity'
import { useRoleLabel } from '../lib/sprintTeam'
import { CountPill, EmptyState, Panel } from '../components/ui'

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

/** The agents the stream named, each once: the system, the Verifier, the gate and a person are not agents. */
function agentsOf(states: Record<string, AgentLiveState>): { identity: AgentIdentity; state: AgentLiveState }[] {
  const byKey = new Map<string, { identity: AgentIdentity; state: AgentLiveState }>()
  for (const [role, state] of Object.entries(states)) {
    const identity = getAgent(role)
    const seen = byKey.get(identity.key)
    if (identity.isAgent && (!seen || (seen.state.lastSeen ?? '') <= (state.lastSeen ?? ''))) byKey.set(identity.key, { identity, state })
  }
  return [...byKey.values()]
}

/** An agent by its name; what it is doing only while the sprint runs. */
function AgentRow({ identity, state, running }: { identity: AgentIdentity; state: AgentLiveState; running: boolean }) {
  const { t } = useTranslation()
  const roleLabel = useRoleLabel()
  return (
    <li className="data-row flex items-center gap-2.5 py-2">
      <div aria-hidden="true" className={`flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-md text-xs font-semibold ${identity.bg} ${identity.color}`}>
        {identity.initials}
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-xs font-medium text-fg">{roleLabel(identity.key)}</p>
        {running && <p className="text-meta truncate">{state.currentActivity || t('dashboard.idle', { defaultValue: 'idle' })}</p>}
      </div>
      {running && <AgentState fsmState={state.fsmState} />}
    </li>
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

export default function SprintOverview({ sprintId, team, autonomy, children }: {
  sprintId: number | null
  /** The roles the sprint's tasks may go to, above the agents. */
  team?: ReactNode
  /** The company's autonomy level, under them. */
  autonomy?: ReactNode
  /** Under the progress, in the main column. */
  children?: ReactNode
}) {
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
  const count   = (status: string) => columns[status]?.length ?? 0

  // An agent works only while its sprint runs (docs/contexts/frontend.md, the
  // "working" status): a stream event of a closed sprint never shows as work.
  const running = sprint?.status === 'active' || sprint?.status === 'needs_split'
  const agents  = agentsOf(agentStates)

  return (
    <div data-testid="dashboard" className="page-container min-w-0 space-y-4 px-0 pt-0 pb-0 sm:px-0 lg:px-0">

      {/* ── What needs a person ────────────────────────────────────── */}
      {sprint?.status === 'needs_split' && sprintId && (
        <NeedsSplitAlert sprintId={sprintId} sprintName={sprint.sprint_name} />
      )}
      {sprint && <SprintNeedsPerson sprint={sprint} columns={columns} />}
      {Array.isArray(quotaData) && quotaData.some((q: any) => q.limit > 0 && (q.used / q.limit) >= 0.8) && (
        <div className="alert-warning items-center py-2.5">
          <AlertTriangle size={15} aria-hidden="true" className="flex-shrink-0" />
          <span className="text-sm">{t('dashboard.quotaAlert', { defaultValue: 'Token quota is above 80% for one or more business units. Consider resetting or increasing limits.' })}</span>
          <Link to="/company/quotas" className="ml-auto flex-shrink-0 text-xs text-warning underline hover:text-warning">{t('dashboard.manageQuotas', { defaultValue: 'Manage quotas' })}</Link>
        </div>
      )}

      {/* ── Main grid ───────────────────────────────────────────────
          One column on a phone, three from lg, four from 2xl: the side
          column keeps one and the main column takes the rest. */}
      <div data-testid="main-grid" className="grid grid-cols-1 items-start gap-4 lg:grid-cols-3 2xl:grid-cols-4">
        <div className="min-w-0 space-y-4 lg:col-span-2 2xl:col-span-3">
          {boardLoading ? (
            <div role="status" className="panel flex items-center justify-center gap-2 p-6 text-xs text-fg-muted">
              <Loader2 size={15} aria-hidden="true" className="animate-spin text-accent motion-reduce:animate-none" />
              {t('dashboard.loadingSprint', { defaultValue: 'Loading sprint data...' })}
            </div>
          ) : sprint && sprintId ? (
            <SprintHealthChart healthScore={analytics?.health_score ?? null}
              counts={{
                total: board?.total ?? 0, done: count('done'), in_review: count('in_review'), in_progress: count('in_progress'),
                blocked: count('blocked'), todo: count('todo'), discarded: count('discarded'),
              }} />
          ) : (
            <EmptyState icon={Cpu} dashed
              title={t('dashboard.noActiveSprint', { defaultValue: 'No active sprint' })}
              description={t('dashboard.launchHint', { defaultValue: 'Launch a sprint below to start working with your agents' })} />
          )}
          {children}
          {sprintId === null && <QuickLaunch onSuccess={id => setActiveSprint(id)} />}
        </div>

        <div data-testid="side-column" className="min-w-0 space-y-4">
          <Panel headingLevel={3} title={t('dashboard.agentRoster', { defaultValue: 'Agent Roster' })}
            count={agents.length > 0
              ? <CountPill count={agents.length} label={t('dashboard.agentCount', { defaultValue: '{{count}} agents', count: agents.length })} />
              : undefined}>
            {team}
            {agents.length > 0 ? (
              <ul className="data-list" aria-label={t('dashboard.agentsSeen')}>
                {agents.map(({ identity, state }) => <AgentRow key={identity.key} identity={identity} state={state} running={running} />)}
              </ul>
            ) : (
              <p className="px-3 py-3 text-xs text-fg-muted">{t('dashboard.noAgents', { defaultValue: 'No agents seen yet.' })}</p>
            )}
            {autonomy}
            {/* The stream only matters while someone can be working. */}
            {running && !isSSEConnected && (
              <p className="flex items-center gap-1.5 border-t border-border px-3 py-2 text-xs text-fg-muted">
                <CircleDashed size={12} aria-hidden="true" />{t('sprint.streamDisconnected')}
              </p>
            )}
            <div className="border-t border-border px-1.5 py-1.5">
              <Link to="/agents" className="btn-tool text-accent hover:text-accent">
                <Settings2 size={12} aria-hidden="true" />
                {t('dashboard.manageAgents', { defaultValue: 'Manage agents' })} <ChevronRight size={12} aria-hidden="true" />
              </Link>
            </div>
          </Panel>
          <QuotaWidget companyId={companyId} />
        </div>
      </div>
    </div>
  )
}
