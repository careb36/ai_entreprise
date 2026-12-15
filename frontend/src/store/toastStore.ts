import { create } from 'zustand'

export type ToastVariant = 'success' | 'error' | 'warning' | 'info'

export interface Toast {
  id: string
  variant: ToastVariant
  message: string
  /** How long a toast that is not an error stays, in ms; an error stays until dismissed. */
  duration?: number
}

/** How long a toast stays when it says nothing else (it waits while pointed at or focused). */
export const TOAST_DURATION_MS = 6_000

interface ToastStore {
  toasts: Toast[]
  push: (toast: Omit<Toast, 'id'>) => void
  dismiss: (id: string) => void
}

/**
 * The toasts on screen, at most three. Each one leaves on its own timer
 * (components/Toast.tsx), so a person can stop it by pointing at it or
 * focusing it, and an error is never taken away before it is dismissed
 * (WCAG 2.2 SC 2.2.1, Timing Adjustable).
 */
export const useToastStore = create<ToastStore>((set) => ({
  toasts: [],
  push: (toast) => {
    const id = crypto.randomUUID()
    set(s => ({ toasts: [...s.toasts.slice(-2), { ...toast, id }] }))
  },
  dismiss: (id) => set(s => ({ toasts: s.toasts.filter(t => t.id !== id) })),
}))

export function useToast() {
  const push = useToastStore(s => s.push)
  return {
    success: (message: string) => push({ variant: 'success', message }),
    error:   (message: string) => push({ variant: 'error',   message }),
    warning: (message: string) => push({ variant: 'warning', message }),
    info:    (message: string) => push({ variant: 'info',    message }),
  }
}
