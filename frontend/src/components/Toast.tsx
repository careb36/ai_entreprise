import { useEffect, useState } from 'react'
import { CheckCircle2, AlertTriangle, Info, XCircle, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { TOAST_DURATION_MS, useToastStore, type Toast, type ToastVariant } from '../store/toastStore'

const VARIANT_STYLES: Record<ToastVariant, { bar: string; icon: string; bg: string; border: string }> = {
  success: { bar: 'bg-success', icon: 'text-success', bg: 'bg-surface-900', border: 'border-success/40' },
  error:   { bar: 'bg-danger',     icon: 'text-danger',     bg: 'bg-surface-900', border: 'border-danger/40'     },
  warning: { bar: 'bg-warning',   icon: 'text-warning',   bg: 'bg-surface-900', border: 'border-warning/40'   },
  info:    { bar: 'bg-accent-emphasis',   icon: 'text-accent',   bg: 'bg-surface-900', border: 'border-accent/40'   },
}

const VARIANT_ICONS: Record<ToastVariant, React.ElementType> = {
  success: CheckCircle2,
  error:   XCircle,
  warning: AlertTriangle,
  info:    Info,
}

function ToastItem({ toast }: { toast: Toast }) {
  const { t } = useTranslation()
  const dismiss = useToastStore(s => s.dismiss)
  const styles  = VARIANT_STYLES[toast.variant]
  const Icon    = VARIANT_ICONS[toast.variant]
  // An error stays until dismissed; any other toast leaves after its time,
  // which waits while the pointer or the focus is on it (WCAG 2.2 SC 2.2.1).
  const lasts = toast.variant === 'error' ? null : toast.duration ?? TOAST_DURATION_MS
  const [held, setHeld] = useState(false)

  useEffect(() => {
    if (lasts === null || held) return
    const timer = setTimeout(() => dismiss(toast.id), lasts)
    return () => clearTimeout(timer)
  }, [lasts, held, toast.id, dismiss])

  return (
    <div
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setHeld(false) }}
      className={`
        relative flex items-start gap-3 w-80 rounded-xl border px-4 py-3 shadow-card-md
        animate-slide-in overflow-hidden pointer-events-auto ${styles.bg} ${styles.border}
      `}
    >
      {/* accent bar */}
      <div aria-hidden="true" className={`absolute left-0 top-0 bottom-0 w-1 ${styles.bar} rounded-l-xl`} />

      <Icon size={16} aria-hidden="true" className={`${styles.icon} shrink-0 mt-0.5`} />

      <p className="flex-1 text-base text-fg leading-snug">
        {toast.variant === 'error' && <span className="sr-only">{t('toast.errorPrefix')} </span>}
        {toast.message}
      </p>

      {/* 24px, the smallest target WCAG 2.2 SC 2.5.8 allows. */}
      <button
        type="button"
        onClick={() => dismiss(toast.id)}
        className="-mr-1 -mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-fg-subtle hover:text-fg transition-colors"
        aria-label={t('common.dismiss', { defaultValue: 'Dismiss' })}
      >
        <X size={14} aria-hidden="true" />
      </button>
    </div>
  )
}

/**
 * The toasts, in a live region that is always in the page (WCAG 2.2 SC 4.1.3,
 * Status Messages): a region created together with its first message is often
 * not read at all, so the region waits empty and only its content changes.
 * Polite, as Sonner's is: a toast never interrupts what is being read.
 */
export function ToastContainer() {
  const toasts = useToastStore(s => s.toasts)
  return (
    <div aria-live="polite" aria-relevant="additions text"
      className="pointer-events-none fixed bottom-6 right-6 z-[9999] flex flex-col gap-2 items-end">
      {toasts.map(t => <ToastItem key={t.id} toast={t} />)}
    </div>
  )
}
