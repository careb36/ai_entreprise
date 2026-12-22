import React, { useState, useRef, useEffect, useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { api, ApiError, type SupportTicket } from '../services/api'
import { useAuthStore } from '../store/useAuthStore'
import { Bot, Bug, LifeBuoy, Send, X, Loader2, Ticket, ChevronRight, RefreshCw, CheckCircle2, Clock, Circle, UserRound } from 'lucide-react'
import { TICKET_STATUS_LOOK, TicketStatusBadge } from './ui'
import { STORAGE_KEY_EMAIL } from '../lib/constants'
import { scrollBehavior } from '../lib/motion'

// ── Types ─────────────────────────────────────────────────────────────────────

type Message  = { id: number; role: 'bot' | 'user'; text: string }
type View     = 'chat' | 'bug-form' | 'my-tickets' | 'ticket-detail'

type TicketSummary = SupportTicket

const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const

// A field's label in the bug form: small, never below gray-400 on the dark panel.
const LABEL = 'mb-1 block text-xs font-medium text-fg-muted'

// What one chat request may carry (backend/app/routers/support.py): this many
// characters a turn and in the whole conversation, the new turn included.
const CHAT_TURN_CHARS = 4_000
const CHAT_TOTAL_CHARS = 16_000

/** The last ten turns before *text*, newest first to fit, and *text*. */
function conversation(messages: Message[], text: string) {
  let room = CHAT_TOTAL_CHARS - text.length
  const earlier: { role: 'assistant' | 'user'; content: string }[] = []
  for (const message of messages.slice(-10).reverse()) {
    const content = message.text.slice(0, CHAT_TURN_CHARS)
    room -= content.length
    if (room < 0) break
    earlier.unshift({ role: message.role === 'bot' ? 'assistant' : 'user', content })
  }
  return [...earlier, { role: 'user' as const, content: text }]
}

// The reporter's email from an earlier report; blocked storage only forgets it.
function storedEmail(): string {
  try { return localStorage.getItem(STORAGE_KEY_EMAIL) || '' } catch { return '' }
}

// ── Component ─────────────────────────────────────────────────────────────────

export const SupportBot: React.FC = () => {
  const { t } = useTranslation()
  const [isOpen, setIsOpen]     = useState(false)
  const [view, setView]         = useState<View>('chat')

  const triggerRef = useRef<HTMLButtonElement>(null)
  const close = useCallback(() => {
    setIsOpen(false)
    triggerRef.current?.focus()
  }, [])

  // Chat
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput]       = useState('')
  const [isSending, setIsSending] = useState(false)
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const textareaRef    = useRef<HTMLTextAreaElement>(null)

  // Bug form
  const [title, setTitle]             = useState('')
  const [description, setDescription] = useState('')
  // Empty until the reporter picks one: a preset would pass for their choice.
  const [severity, setSeverity]       = useState<'' | 'low'|'medium'|'high'|'critical'>('')
  const [reporterEmail, setReporterEmail] = useState(
    () => storedEmail() || ''
  )
  const [submitting, setSubmitting]   = useState(false)

  // Tickets. A signed-in user sees the tickets reported with their account
  // email (support admins see any); the API answers 403 for another email.
  const signedIn = useAuthStore(state => Boolean(state.expiresAt && state.expiresAt > Date.now()))
  const accountEmail = useAuthStore(state => state.user?.email)
  const [email, setEmail] = useState(
    () => accountEmail || storedEmail() || ''
  )
  const [ticketsForbidden, setTicketsForbidden] = useState(false)
  // The profile can load after the bot mounts (login, first page load).
  useEffect(() => {
    if (accountEmail) setEmail(current => current || accountEmail)
  }, [accountEmail])
  const [tickets, setTickets]         = useState<TicketSummary[]>([])
  const [loadingTickets, setLoadingTickets] = useState(false)
  const [selectedTicket, setSelectedTicket] = useState<any>(null)

  // Reset greeting on language change. The assistant answers signed-in people
  // only; the report form is for anyone.
  useEffect(() => {
    setMessages([{ id: 0, role: 'bot', text: t(signedIn ? 'support.greeting' : 'support.chatSignIn') }])
  }, [t, signedIn])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: scrollBehavior() })
  }, [messages, isSending])

  // ── Chat ──────────────────────────────────────────────────────────────────

  const addMsg = (role: 'bot' | 'user', text: string) =>
    setMessages(prev => [...prev, { id: Date.now() + Math.random(), role, text }])

  const handleSend = async () => {
    const text = input.trim()
    if (!text || isSending) return
    setInput('')
    addMsg('user', text)
    setIsSending(true)
    try {
      // The backend reads the whole conversation, oldest first, as `messages`.
      const res = await api.supportChat(conversation(messages, text))
      addMsg('bot', res?.reply || t('support.noResponse'))
    } catch (error) {
      addMsg('bot', error instanceof ApiError && error.status === 429
        ? t('support.chatLimited', { count: error.retryAfter ?? 60 })
        : t('support.chatUnavailable'))
    } finally {
      setIsSending(false)
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleSend() }
  }

  // Auto-grow textarea
  const handleInputChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value)
    const el = e.target
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 120) + 'px'
  }

  // Relative date formatter
  const { i18n } = useTranslation()
  function relativeDate(iso: string | null): string {
    if (!iso) return ''
    try {
      const diff = Date.now() - new Date(iso).getTime()
      const mins = Math.floor(diff / 60000)
      if (mins < 1)  return t('glassroom.justNow', 'just now')
      if (mins < 60) return t('glassroom.minutesAgo', '{{n}} min ago').replace('{{n}}', String(mins))
      const hrs = Math.floor(mins / 60)
      if (hrs < 24)  return t('glassroom.hoursAgo', '{{n}} h ago').replace('{{n}}', String(hrs))
      return new Intl.DateTimeFormat(i18n.language, { month: 'short', day: 'numeric' }).format(new Date(iso))
    } catch { return '' }
  }

  // ── Bug form submit ────────────────────────────────────────────────────────

  const handleSubmitBug = async () => {
    if (!title.trim() || !description.trim()) return
    setSubmitting(true)
    try {
      const res = await api.reportBug({
        title: title.trim(),
        description: description.trim(),
        severity: severity || undefined,
        reporter_email: reporterEmail.trim() || undefined,
        browser_info: {
          userAgent: navigator.userAgent,
          url: window.location.href,
          viewport: `${window.innerWidth}x${window.innerHeight}`,
        },
      })
      // Save email for ticket lookup
      if (reporterEmail.trim()) {
        try { localStorage.setItem(STORAGE_KEY_EMAIL, reporterEmail.trim()) } catch { /* lookup by typing it */ }
        setEmail(reporterEmail.trim())
      }
      // Reset form
      setTitle(''); setDescription(''); setSeverity(''); setReporterEmail('')
      // Return to chat with confirmation
      setView('chat')
      addMsg('bot',
        `✅ ${t('support.ticketCreated', { num: res.ticket_num })}\n\n` +
        `📋 ${t('support.ticketTrackHint')}`
      )
    } catch {
      addMsg('bot', t('common.error'))
      setView('chat')
    } finally {
      setSubmitting(false)
    }
  }

  // ── Ticket list ────────────────────────────────────────────────────────────

  const loadTickets = async (emailOverride?: string) => {
    const q = (emailOverride || email).trim()
    if (!q) return
    setLoadingTickets(true)
    setTicketsForbidden(false)
    try {
      const res = await api.listTickets({ reporter_email: q })
      setTickets(res.tickets || [])
    } catch (error) {
      setTicketsForbidden(error instanceof ApiError && error.status === 403)
      setTickets([])
    } finally {
      setLoadingTickets(false)
    }
  }

  const loadTicketDetail = async (num: string) => {
    try {
      const res = await api.getTicket(num)
      setSelectedTicket(res)
      setView('ticket-detail')
    } catch { /* ignore */ }
  }

  // ── Helpers ───────────────────────────────────────────────────────────────

  // An unknown status reads as open, as it always has here.
  const StatusBadge = ({ status }: { status: string }) => (
    <TicketStatusBadge status={status in TICKET_STATUS_LOOK ? status : 'open'} />
  )

  const headerTitle = () => {
    if (view === 'bug-form')      return t('support.reportBug')
    if (view === 'my-tickets')    return t('support.myTickets')
    if (view === 'ticket-detail') return selectedTicket?.ticket_num ?? '...'
    return t('support.title')
  }

  const HeaderIcon = view === 'bug-form' ? Bug : view === 'chat' ? Bot : Ticket

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div className="md:relative" onKeyDown={event => {
      if (event.key === 'Escape' && isOpen) {
        event.stopPropagation()
        close()
      }
    }}>
      <button ref={triggerRef} type="button"
        onClick={() => setIsOpen(p => !p)}
        aria-expanded={isOpen} aria-controls="support-panel"
        className={`btn-tool w-8 justify-center px-0 ${isOpen ? 'btn-tool-on' : ''}`}
        title={t('support.open')}>
        <LifeBuoy size={16} aria-hidden="true" />
      </button>

      {isOpen && (
        <div id="support-panel" role="dialog" aria-label={t('support.title')}
          className="fixed right-2 top-12 z-50 flex max-h-[calc(100dvh-4rem)] w-[min(340px,calc(100vw-1rem))] flex-col overflow-hidden rounded-lg border border-border bg-surface-raised shadow-raised md:absolute md:right-0 md:top-full md:mt-1">

          {/* Header */}
          <div className="flex items-center justify-between gap-2 border-b border-surface-700 px-3 py-2">
            <div className="flex min-w-0 items-center gap-1.5">
              {view !== 'chat' && (
                <button type="button" aria-label={t('common.back')} onClick={() => setView('chat')} className="btn-tool w-8 shrink-0 justify-center px-0">
                  <ChevronRight size={16} className="rotate-180" aria-hidden="true" />
                </button>
              )}
              <HeaderIcon size={15} aria-hidden="true" className="shrink-0 text-accent" />
              <div className="min-w-0">
                <h3 className="truncate text-sm font-semibold text-fg">{headerTitle()}</h3>
                <p className="text-meta">{t('support.online')}</p>
              </div>
            </div>
            <div className="flex shrink-0 gap-0.5">
              <button type="button" onClick={() => setView('bug-form')}
                aria-pressed={view === 'bug-form'}
                className={`btn-tool w-8 justify-center px-0 ${view === 'bug-form' ? 'btn-tool-on' : ''}`}
                title={t('support.reportBug')}><Bug size={15} aria-hidden="true" /></button>
              <button type="button" onClick={() => { setView('my-tickets'); if (email) loadTickets() }}
                aria-pressed={view === 'my-tickets' || view === 'ticket-detail'}
                className={`btn-tool w-8 justify-center px-0 ${view === 'my-tickets' || view === 'ticket-detail' ? 'btn-tool-on' : ''}`}
                title={t('support.myTickets')}><Ticket size={15} aria-hidden="true" /></button>
              <button type="button" onClick={close} className="btn-tool w-8 justify-center px-0"
                aria-label={t('common.close')}><X size={15} aria-hidden="true" /></button>
            </div>
          </div>

          {/* ── CHAT ──────────────────────────────────────────────────── */}
          {view === 'chat' && (<>
            {/* A log: each new message is read out as it arrives (WCAG 2.2 SC 4.1.3). */}
            <div role="log" aria-label={t('support.conversation')} className="flex h-56 flex-col gap-2 overflow-y-auto bg-surface-950/60 p-3">
              {messages.map(m => (
                <div key={m.id}
                  className={`max-w-[90%] whitespace-pre-wrap break-words rounded-xl px-3 py-2 text-sm leading-snug ${
                    m.role === 'bot'
                      ? 'self-start rounded-tl-none border border-surface-700 bg-surface-800 text-fg'
                      : 'self-end rounded-tr-none bg-accent-emphasis text-fg-on-emphasis'
                  }`}>{m.text}</div>
              ))}
              {isSending && (
                <div role="status" className="flex items-center gap-2 self-start rounded-xl rounded-tl-none border border-surface-700 bg-surface-800 px-3 py-2 text-fg">
                  <Loader2 size={13} aria-hidden="true" className="animate-spin motion-reduce:animate-none" /><span className="text-xs">{t('support.thinking')}</span>
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
            <div className="border-t border-surface-700 p-3">
              <div className="flex items-end gap-2">
                <textarea ref={textareaRef} value={input} aria-label={t('support.inputLabel')}
                  onChange={handleInputChange} onKeyDown={handleKeyDown}
                  placeholder={t('support.inputPlaceholder')} rows={2} maxLength={CHAT_TURN_CHARS} disabled={!signedIn}
                  className="input flex-1 resize-none text-sm" />
                <button type="button" aria-label={t('support.send')} onClick={handleSend} disabled={!signedIn || isSending || !input.trim()}
                  className="btn-primary self-end px-2.5">
                  <Send size={16} aria-hidden="true" />
                </button>
              </div>
              <p className="text-meta mt-1">{t('support.enterToSend')}</p>
            </div>
          </>)}

          {/* ── BUG FORM — simple, fast ─────────────────────────────── */}
          {view === 'bug-form' && (
            <div className="flex flex-col overflow-y-auto">
              <div className="space-y-3 p-3">
                <p className="text-xs text-fg-muted">{t('support.form.hint')}</p>

                <label className="block">
                  <span className={LABEL}>{t('support.form.title')} *</span>
                  <input value={title} onChange={e => setTitle(e.target.value)}
                    placeholder={t('support.form.titlePlaceholder')} maxLength={300}
                    className="input text-sm" />
                </label>

                <label className="block">
                  <span className={LABEL}>{t('support.description')} *</span>
                  <textarea value={description} onChange={e => setDescription(e.target.value)}
                    placeholder={t('support.form.descPlaceholder')} rows={3} maxLength={20_000}
                    className="input resize-none text-sm" />
                </label>

                <label className="block">
                  <span className={LABEL}>{t('support.severity')}</span>
                  <select value={severity} onChange={e => setSeverity(e.target.value as any)}
                    className="select text-sm">
                    <option value="">{t('support.severityNotSure', { defaultValue: 'Not sure' })}</option>
                    {SEVERITIES.map(s => (
                      <option key={s} value={s}>{t(`support.${s}`)}</option>
                    ))}
                  </select>
                </label>

                <label className="block">
                  <span className={LABEL}>{t('support.emailToTrack')}</span>
                  <input type="email" value={reporterEmail} onChange={e => setReporterEmail(e.target.value)}
                    placeholder={t('support.emailPlaceholder', { defaultValue: 'you@company.com' })} maxLength={320}
                    className="input text-sm" />
                  <span className="text-meta mt-1 block">{t('support.emailHint')}</span>
                </label>
              </div>

              <div className="flex gap-2 border-t border-surface-700 p-3">
                <button type="button" onClick={() => setView('chat')}
                  className="btn-secondary btn-sm flex-1">{t('common.cancel')}</button>
                <button type="button" onClick={handleSubmitBug}
                  disabled={submitting || !title.trim() || !description.trim()}
                  className="btn-primary btn-sm flex-1">
                  {submitting && <Loader2 size={14} aria-hidden="true" className="animate-spin motion-reduce:animate-none" />}
                  {submitting ? t('support.submitting') : t('support.submit')}
                </button>
              </div>
            </div>
          )}

          {/* ── MY TICKETS — status tracking ───────────────────────── */}
          {view === 'my-tickets' && (
            <div className="flex h-[340px] flex-col">
              <div className="flex gap-2 border-b border-surface-700 p-3">
                <input type="email" value={email} onChange={e => setEmail(e.target.value)}
                  aria-label={t('support.emailToSearch')}
                  onKeyDown={e => e.key==='Enter' && loadTickets()}
                  placeholder={t('support.emailToSearch')}
                  className="input control-sm flex-1" />
                <button type="button" aria-label={t('support.searchTickets')} onClick={() => loadTickets()} disabled={!email.trim() || loadingTickets}
                  className="btn-tool w-8 justify-center border border-surface-700 px-0">
                  {loadingTickets
                    ? <Loader2 size={15} aria-hidden="true" className="animate-spin motion-reduce:animate-none" />
                    : <RefreshCw size={15} aria-hidden="true" />}
                </button>
              </div>

              <div className="data-list flex-1 overflow-y-auto">
                {!loadingTickets && tickets.length === 0 && (
                  <p className="mt-10 px-4 text-center text-xs text-fg-muted">
                    {ticketsForbidden
                      ? t('support.ownTicketsOnly', { email: accountEmail ?? '', defaultValue: 'You can only see the tickets reported with your account email ({{email}}).' })
                      : t('support.noTickets')}
                  </p>
                )}
                {tickets.map(tk => (
                  <button type="button" key={tk.ticket_num} onClick={() => loadTicketDetail(tk.ticket_num)}
                    className="data-row-link w-full text-left">
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-accent">{tk.ticket_num}</span>
                      <StatusBadge status={tk.status} />
                    </div>
                    <p className="truncate text-sm text-fg">{tk.title}</p>
                    <p className="text-meta mt-0.5 tabular-nums">
                      {relativeDate(tk.updated_at)}
                    </p>
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* ── TICKET DETAIL — what the user cares about ──────────── */}
          {view === 'ticket-detail' && selectedTicket && (
            <div className="max-h-[380px] overflow-y-auto">
              <div className="space-y-4 p-3">

                {/* Status — front and centre */}
                <div className="rounded-lg border border-surface-700 bg-surface-950/60 p-3 text-center">
                  <p className="text-meta mb-1 font-medium">{t('support.currentStatus')}</p>
                  <div className="flex justify-center"><StatusBadge status={selectedTicket.status} /></div>
                  {selectedTicket.status === 'resolved' && selectedTicket.resolution && (
                    <div className="mt-2 rounded-md border border-success/40 bg-success-subtle p-2 text-left">
                      <p className="text-xs font-medium text-success">{t('support.resolution')}</p>
                      <p className="mt-0.5 text-xs text-success">{selectedTicket.resolution}</p>
                    </div>
                  )}
                </div>

                {/* Ticket info */}
                <div>
                  <p className="text-sm font-semibold text-fg">{selectedTicket.title}</p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    {selectedTicket.severity && <span className="chip">{selectedTicket.severity}</span>}
                    {selectedTicket.category && <span className="chip">{selectedTicket.category}</span>}
                    {selectedTicket.assigned_to && (
                      <span className="text-meta inline-flex items-center gap-1">
                        <UserRound size={11} aria-hidden="true" />{selectedTicket.assigned_to}
                      </span>
                    )}
                  </div>
                </div>

                <p className="text-xs leading-relaxed text-fg">{selectedTicket.description}</p>

                {selectedTicket.agent_reply && (
                  // The agent's reply is a claim: dashed, as the board's reported signals are.
                  <div className="rounded-lg border border-dashed border-surface-700 p-3">
                    <p className="text-xs font-medium text-fg-muted">{t('support.agentReply', { defaultValue: 'Reply from the Support agent' })}</p>
                    <p className="mt-0.5 whitespace-pre-wrap text-xs text-fg">{selectedTicket.agent_reply}</p>
                  </div>
                )}

                {/* Timeline */}
                <div className="space-y-2 border-t border-surface-700 pt-3">
                  <p className="text-xs font-medium text-fg-muted">{t('support.timeline')}</p>
                  <div className="text-meta space-y-1.5">
                    <div className="flex items-start gap-2">
                      <Circle size={10} aria-hidden="true" className="mt-0.5 shrink-0 text-accent" />
                      <span>{t('support.created')}: <span className="text-fg">{relativeDate(selectedTicket.created_at)}</span></span>
                    </div>
                    {selectedTicket.updated_at !== selectedTicket.created_at && (
                      <div className="flex items-start gap-2">
                        <Clock size={10} aria-hidden="true" className="mt-0.5 shrink-0 text-warning" />
                        <span>{t('support.updated')}: <span className="text-fg">{relativeDate(selectedTicket.updated_at)}</span></span>
                      </div>
                    )}
                    {selectedTicket.resolved_at && (
                      <div className="flex items-start gap-2">
                        <CheckCircle2 size={10} aria-hidden="true" className="mt-0.5 shrink-0 text-success" />
                        <span>{t('support.resolved')}: <span className="text-fg">{new Date(selectedTicket.resolved_at).toLocaleString()}</span></span>
                      </div>
                    )}
                  </div>
                </div>

              </div>
            </div>
          )}

        </div>
      )}
    </div>
  )
}
