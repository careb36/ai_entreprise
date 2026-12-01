import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { AgentMessage } from '../../store/agentStore'
import { copyText } from '../../lib/copyText'
import {
  AlertTriangle, Check, ChevronDown, ChevronRight, Copy, Eye, Loader2, SplitSquareVertical,
} from 'lucide-react'
import { FRESH_ACTIVITY_MS, type AgentIdentity } from './identity'
import type { ActiveAgent, GroupState } from './liveStatus'
import { formatElapsed, formatTime } from './format'

// ── Atoms ─────────────────────────────────────────────────────────────────────

export function AgentAvatar({ identity, size = 'md' }: { identity: AgentIdentity; size?: 'sm' | 'md' | 'lg' }) {
  const dims = { sm: 'w-5 h-5 text-xs', md: 'w-8 h-8 text-xs', lg: 'w-10 h-10 text-base' }[size]
  return (
    <div className={`${dims} ${identity.bg} ${identity.ring} ring-1 rounded-md flex items-center justify-center font-semibold text-fg shrink-0 select-none`}>
      {identity.initials}
    </div>
  )
}

const STATE_LOOK: Record<GroupState, { cls: string; spin?: boolean }> = {
  working:   { cls: 'bg-accent-subtle text-accent border-accent/40', spin: true },
  started:   { cls: 'bg-neutral-subtle text-fg-muted border-border' },
  approved:  { cls: 'bg-success-subtle text-success border-success/40' },
  delivered: { cls: 'bg-success-subtle text-success border-success/40' },
  refused:   { cls: 'bg-warning-subtle text-warning border-warning/40' },
  blocked:   { cls: 'bg-danger-subtle text-danger border-danger/40' },
  error:     { cls: 'bg-danger-subtle text-danger border-danger/40' },
  update:    { cls: 'bg-warning-subtle text-warning border-warning/40' },
  split:     { cls: 'bg-warning-subtle text-warning border-warning/40' },
}

/** A message group's latest state (`liveStatus.groupState`); "working" only while the backend says so. */
export function StateBadge({ state }: { state: GroupState }) {
  const { t } = useTranslation()
  const look = STATE_LOOK[state]
  return (
    <span data-state={state} className={`inline-flex items-center gap-1 text-xs px-1.5 leading-5 rounded border font-medium ${look.cls}`}>
      {look.spin && <Loader2 size={12} aria-hidden="true" className="animate-spin motion-reduce:animate-none" />}
      {(state === 'error' || state === 'blocked') && <AlertTriangle size={12} aria-hidden="true" />}
      {state === 'split' && <SplitSquareVertical size={12} aria-hidden="true" />}
      {t(`glassroom.badgeLabels.${state}`)}
    </span>
  )
}

export function CopyBtn({ text }: { text: string }) {
  const { t } = useTranslation()
  const [copied, setCopied] = useState<boolean | null>(null)
  const copy = async () => {
    const ok = await copyText(text)
    setCopied(ok)
    if (ok) setTimeout(() => setCopied(null), 1500)
  }
  return (
    <button
      onClick={copy}
      className="opacity-0 group-hover/msg:opacity-100 transition-opacity p-1 rounded hover:bg-fg/10"
      title={copied === false ? t('common.copyFailed') : t('glassroom.copy')}
    >
      {copied === true ? <Check size={13} className="text-success" /> : <Copy size={13} className="text-fg-subtle" />}
    </button>
  )
}

export function PreviewCard({ preview, task }: { preview: string; task?: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  if (!preview) return null
  return (
    <div className="mt-1.5 rounded-md border border-border bg-surface-raised overflow-hidden">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(v => !v)}
        className="flex items-center gap-1.5 w-full text-left px-3 py-1.5 hover:bg-surface-hover transition-colors motion-reduce:transition-none"
      >
        {open ? <ChevronDown size={12} aria-hidden="true" className="text-fg-subtle" /> : <ChevronRight size={12} aria-hidden="true" className="text-fg-subtle" />}
        <Eye size={12} aria-hidden="true" className="text-accent" />
        <span className="text-xs text-fg-muted font-medium truncate flex-1">{task || t('glassroom.viewDeliverable', { defaultValue: 'View deliverable' })}</span>
      </button>
      {open && (
        <div className="px-3 pb-2.5 pt-1 border-t border-surface-700/50">
          <pre className="text-xs text-fg whitespace-pre-wrap break-words font-mono leading-relaxed max-h-48 overflow-y-auto">
            {preview}
          </pre>
        </div>
      )}
    </div>
  )
}

export function DateSeparator({ date }: { date: string }) {
  return (
    <div className="flex items-center gap-3 py-2 px-4">
      <div className="flex-1 h-px bg-surface-700/60" />
      <span className="text-xs font-semibold text-fg-muted bg-canvas px-2.5 py-0.5 rounded-full border border-surface-700">
        {date}
      </span>
      <div className="flex-1 h-px bg-surface-700/60" />
    </div>
  )
}

/** An agent with a run in flight now (the backend's record), and on what. */
export function TypingIndicator({ agent }: { agent: ActiveAgent }) {
  const { t } = useTranslation()
  const { identity, elapsedMs, taskTitle, kind } = agent
  const isFresh = elapsedMs <= FRESH_ACTIVITY_MS
  const statusLabel = kind === 'review'
    ? t('glassroom.agentReviewing')
    : isFresh ? t('glassroom.agentActivelyThinking') : t('glassroom.agentStillWorking')

  return (
    <div className="flex items-center gap-2.5 px-4 py-2 animate-fade-in">
      <AgentAvatar identity={identity} size="sm" />
      <span className={`text-xs font-medium ${identity.color}`}>{identity.label}</span>
      {isFresh ? (
        <span className="flex gap-0.5 items-center">
          {[0, 1, 2].map(i => (
            <span
              key={i}
              className="typing-dot w-1.5 h-1.5 rounded-full bg-neutral-emphasis"
              style={{ animation: `typingBounce 1.2s ease-in-out ${i * 0.15}s infinite` }}
              aria-hidden="true"
            />
          ))}
        </span>
      ) : (
        <Loader2 size={12} aria-hidden="true" className="text-fg-subtle animate-spin motion-reduce:animate-none" />
      )}
      <span className="text-xs text-fg-subtle italic truncate">
        {statusLabel}{elapsedMs > 0 ? ` · ${formatElapsed(elapsedMs)}` : ''}{taskTitle ? ` · ${taskTitle}` : ''}
      </span>
    </div>
  )
}

/** Where the sprint closed in the feed: what follows happened after it (the integration, late events). */
export function AfterCloseSeparator() {
  const { t } = useTranslation()
  return (
    <div role="separator" className="flex items-center gap-3 py-2 px-4">
      <div className="flex-1 h-px bg-warning-subtle" />
      <span className="text-xs font-semibold text-warning bg-canvas px-2.5 py-0.5 rounded-full border border-warning/40">
        {t('glassroom.afterClose')}
      </span>
      <div className="flex-1 h-px bg-warning-subtle" />
    </div>
  )
}

/** NeedsSplit inline banner — shown in the feed when that event arrives. */
export function NeedsSplitBanner({ message }: { message: AgentMessage }) {
  const { t } = useTranslation()
  return (
    <div className="mx-4 my-2 flex items-start gap-3 p-3 rounded-lg border border-warning/40 bg-warning-subtle animate-fade-in">
      <SplitSquareVertical size={15} className="text-warning shrink-0 mt-0.5" />
      <div className="flex-1 min-w-0">
        <p className="text-xs font-semibold text-warning">{t('glassroom.scopeExceeded', { defaultValue: 'Sprint scope exceeded' })}</p>
        <p className="text-xs text-fg-muted mt-0.5 break-words">{message.content}</p>
        <p className="text-xs text-fg-subtle mt-0.5">{formatTime(message.timestamp)}</p>
      </div>
    </div>
  )
}
