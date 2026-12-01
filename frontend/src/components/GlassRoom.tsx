/**
 * GlassRoom — enterprise agents room.
 *
 * Three columns: the agents, the message feed, the sprint's live state. The
 * room uses the design system's tokens like every other page; the feed scrolls
 * inside the page, never a page scroll around it.
 *
 * The parts live in ./glassroom/: the columns, the panels, the atoms, and the
 * hooks that derive the feed and the sprint's state from the stream.
 */

import { useEffect, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { useAgentStore } from '../store/agentStore'
import { useSprintBoard, useSprintLiveState, useQuotas } from '../hooks/useQueries'
import { useAppStore } from '../store/useAppStore'
import { ZapOff } from 'lucide-react'
import { getEventTypes } from './glassroom/format'
import { groupMessages } from './glassroom/groupMessages'
import { useAutoScroll, useClockTick, useFeedFilters } from './glassroom/useFeed'
import { activeAgentsFrom, agentsSeen, healthEntries as buildHealthEntries, memoryRetrievals } from './glassroom/liveStatus'
import { useAutonomyTree, useQuotaTelemetry, useSprintTasks } from './glassroom/useSprintInsights'
import { TopBar } from './glassroom/TopBar'
import { LeftSidebar } from './glassroom/LeftSidebar'
import { MessageFeed } from './glassroom/MessageFeed'
import { RightPanel } from './glassroom/RightPanel'
import { Button } from './ui'

export default function GlassRoom({ sprintId: propSprintId }: { sprintId: string }) {
  const { t } = useTranslation()
  const eventTypes = useMemo(() => getEventTypes(t), [t])

  const { messages, agentStates, isConnected, connectionError, connect, disconnect, lastRetro } = useAgentStore()
  const activeSprintId = useAppStore(s => s.activeSprintId)
  const companyId = useAppStore(s => s.companyId)

  const numericId   = propSprintId ? parseInt(propSprintId, 10) : (activeSprintId ?? null)
  const { data: board } = useSprintBoard(isNaN(numericId as number) ? null : numericId)
  // Who works now and the health tiles: the backend's records, not the stream.
  const { data: live } = useSprintLiveState(isNaN(numericId as number) ? null : numericId)
  const { data: quotas } = useQuotas(companyId)
  const sprint = board?.sprint

  useEffect(() => {
    if (propSprintId) connect(propSprintId)
    return () => { disconnect() }
  }, [propSprintId])

  const { messagesEndRef, containerRef, isAtBottom, handleScroll } = useAutoScroll(messages)
  const clockTick = useClockTick()
  const filters = useFeedFilters(messages)
  const { filteredMessages, isFiltered } = filters

  const closedAt = live?.closed_at ?? null
  const grouped = useMemo(() => groupMessages(filteredMessages, closedAt), [filteredMessages, closedAt])
  const activeAgents = useMemo(() => activeAgentsFrom(live, clockTick), [live, clockTick])
  const onlineAgents = useMemo(() => agentsSeen(messages), [messages])
  const memoryHits = useMemo(() => memoryRetrievals(messages), [messages])
  const sprintTasks = useSprintTasks(board)
  const quotaTelemetry = useQuotaTelemetry(quotas)
  const healthEntries = useMemo(
    () => buildHealthEntries({ live, isConnected, memoryHits, now: clockTick, t }),
    [live, isConnected, memoryHits, clockTick, t],
  )
  const autonomyTree = useAutonomyTree(messages, sprintTasks, t)

  return (
    <div className="flex flex-col min-h-full lg:h-full bg-surface">
      {/* Typing animation */}
      <style>{`
        @keyframes typingBounce {
          0%, 60%, 100% { transform: translateY(0) }
          30% { transform: translateY(-4px) }
        }
        @media (prefers-reduced-motion: reduce) { .typing-dot { animation: none !important } }
      `}</style>

      {/* ── Top bar ───────────────────────────────────────────────── */}
      <TopBar
        sprintId={propSprintId}
        sprintName={sprint?.sprint_name}
        scopeSize={sprint?.scope_size}
        isConnected={isConnected}
        filters={filters}
        eventTypes={eventTypes}
        onlineAgents={onlineAgents}
      />

      {/* ── Connection error ───────────────────────────────────────── */}
      {connectionError && (
        <div role="alert" className="mx-3 mt-2 flex shrink-0 items-center gap-2 rounded-md border border-danger/40 bg-danger-subtle px-3 py-2">
          <ZapOff size={14} aria-hidden="true" className="shrink-0 text-danger" />
          <p className="flex-1 text-sm text-danger">{connectionError}</p>
          {propSprintId && (
            <Button size="sm" onClick={() => connect(propSprintId)}>{t('glassroom.retryConnection')}</Button>
          )}
        </div>
      )}

      {/* ── Body: sidebar + feed + panel ──────────────────────────── */}
      <div className="flex flex-1 min-h-0 flex-col overflow-visible lg:grid lg:grid-cols-[15rem_minmax(0,1fr)_22rem] 2xl:grid-cols-[17rem_minmax(0,1.2fr)_24rem] lg:overflow-hidden">
        {/* Left sidebar */}
        <LeftSidebar
          sprintId={propSprintId}
          scope={sprint?.scope_size}
          status={sprint?.status}
          integrationState={sprint?.integration_state}
          pauseReason={live?.pause_reason ?? sprint?.pause_reason}
          pauseKind={live?.pause_kind ?? sprint?.pause_kind}
          activeAgents={activeAgents}
          onlineAgents={onlineAgents}
        />

        {/* Message feed */}
        <MessageFeed
          sprintId={propSprintId}
          messages={messages}
          grouped={grouped}
          filteredCount={filteredMessages.length}
          isFiltered={isFiltered}
          isConnected={isConnected}
          connectionError={connectionError}
          activeAgents={activeAgents}
          sprintStatus={sprint?.status}
          containerRef={containerRef}
          messagesEndRef={messagesEndRef}
          isAtBottom={isAtBottom}
          handleScroll={handleScroll}
        />

        {/* Right panel */}
        <RightPanel
          sprintId={propSprintId}
          agentStates={agentStates}
          activeAgents={activeAgents}
          sprintTasks={sprintTasks}
          healthEntries={healthEntries}
          autonomyTree={autonomyTree}
          quotaTelemetry={quotaTelemetry}
          lastRetro={lastRetro}
        />
      </div>
    </div>
  )
}
