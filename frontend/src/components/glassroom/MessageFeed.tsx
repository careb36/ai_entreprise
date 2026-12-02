import type { RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import type { AgentMessage } from '../../store/agentStore'
import { Bot, ChevronDown, Loader2, SplitSquareVertical } from 'lucide-react'
import type { ActiveAgent } from './liveStatus'
import type { MessageGroup } from './types'
import { AfterCloseSeparator, DateSeparator, NeedsSplitBanner, TypingIndicator } from './atoms'
import { SlackMessageGroup } from './MessageGroup'
import { pinToBottom } from './useFeed'
import { Button, EmptyState } from '../ui'

/** The middle column: the grouped feed, who is typing, the scroll prompt and the status bar. */
export function MessageFeed({
  sprintId, messages, grouped, filteredCount, isFiltered, isConnected, connectionError, activeAgents,
  sprintStatus, containerRef, messagesEndRef, isAtBottom, handleScroll,
}: {
  sprintId: string
  messages: AgentMessage[]
  grouped: { date: string; groups: MessageGroup[] }[]
  filteredCount: number
  isFiltered: string
  isConnected: boolean
  connectionError: string | null
  activeAgents: ActiveAgent[]
  sprintStatus?: string
  containerRef: RefObject<HTMLDivElement>
  messagesEndRef: RefObject<HTMLDivElement>
  isAtBottom: boolean
  handleScroll: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="relative flex-1 flex flex-col min-w-0 overflow-visible lg:overflow-hidden">
      <div
        ref={containerRef}
        onScroll={handleScroll}
        className="min-h-80 py-2 overflow-visible lg:flex-1 lg:overflow-x-hidden lg:overflow-y-auto"
      >
        {messages.length === 0 ? (
          !isConnected && !connectionError ? (
            /* Connecting skeleton */
            <div className="flex flex-col gap-4 p-4 animate-pulse motion-reduce:animate-none">
              {[80, 60, 95, 45, 70].map((w, i) => (
                <div key={i} className="flex gap-3 items-start">
                  <div className="w-8 h-8 rounded-md bg-surface-hover shrink-0" />
                  <div className="flex-1 space-y-2">
                    <div className="h-2.5 bg-surface-700 rounded-full" style={{ width: `${w}%` }} />
                    <div className="h-2 bg-surface-hover rounded-full" style={{ width: `${w * 0.6}%` }} />
                  </div>
                </div>
              ))}
              <p className="text-center text-xs text-fg-subtle pt-2">{t('glassroom.connecting')}</p>
            </div>
          ) : (
            <div className="flex h-full items-center justify-center px-6">
              <EmptyState icon={Bot} title={t('glassroom.waiting')} description={t('glassroom.emptyState')} />
            </div>
          )
        ) : (
          grouped.map((day, di) => (
            <div key={di}>
              <DateSeparator date={day.date} />
              {day.groups.map((g, gi) => {
                if (g.messages[0]?.type === ('needs_split' as AgentMessage['type'])) {
                  return <NeedsSplitBanner key={`${di}-${gi}`} message={g.messages[0]} />
                }
                return (
                  <div key={`${di}-${gi}`}>
                    {g.afterClose && <AfterCloseSeparator />}
                    <SlackMessageGroup group={g} sprintId={sprintId} activeAgents={activeAgents} />
                  </div>
                )
              })}
            </div>
          ))
        )}

        {activeAgents.map(a => <TypingIndicator key={a.key} agent={a} />)}
        <div ref={messagesEndRef} />
      </div>

      {/* Scroll-to-bottom prompt */}
      {!isAtBottom && messages.length > 0 && (
        <div className="absolute bottom-14 left-1/2 -translate-x-1/2">
          <Button variant="primary" size="sm" icon={ChevronDown} onClick={() => pinToBottom(containerRef.current)} className="shadow-raised">
            {t('glassroom.newMessages')}
          </Button>
        </div>
      )}

      {/* Status bar */}
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-t border-border bg-surface px-4 py-1.5">
        <span className={`flex items-center gap-1.5 text-xs font-medium ${isConnected ? 'text-success' : 'text-fg-subtle'}`}>
          <span aria-hidden="true" className={`w-1.5 h-1.5 rounded-full ${isConnected ? 'bg-success' : 'bg-neutral-emphasis'}`} />
          {isConnected ? t('glassroom.connected') : t('glassroom.disconnected')}
        </span>
        <span className="text-xs text-fg-subtle">·</span>
        <span className="text-xs text-fg-subtle tabular-nums">
          {t('glassroom.eventCount', { value: isFiltered ? `${filteredCount} / ${messages.length}` : String(messages.length) })}
        </span>
        {activeAgents.length > 0 && (
          <>
            <span className="text-xs text-fg-subtle">·</span>
            <span className="text-xs text-success flex items-center gap-1">
              <Loader2 size={12} aria-hidden="true" className="animate-spin motion-reduce:animate-none" />
              {t('glassroom.agentsWorkingCount', { count: activeAgents.length })}
            </span>
          </>
        )}
        {sprintStatus === 'needs_split' && (
          <>
            <span className="text-xs text-fg-subtle">·</span>
            <span className="flex items-center gap-1 text-xs text-warning font-medium">
              <SplitSquareVertical size={12} aria-hidden="true" />
              {t('glassroom.needsSplit')}
            </span>
          </>
        )}
      </div>
    </div>
  )
}
