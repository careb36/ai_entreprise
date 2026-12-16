import { useEffect, useRef, type KeyboardEvent } from 'react'
import { trapTab } from '../shell/useIsPhone'

/**
 * A modal dialog's keyboard contract, after the WAI-ARIA Authoring Practices'
 * Dialog (Modal) pattern: focus moves into the dialog as it opens, Tab and
 * Shift+Tab stay inside it (`aria-modal` hides the page from a screen reader
 * but not from the Tab key), Escape closes it unless `canClose` says it cannot
 * now (a run starting), and closing gives focus back to the control that
 * opened it, or nowhere if that control is gone (WCAG 2.2 SC 2.1.1, 2.4.3).
 *
 * Spread `onKeyDown` and `ref` on the element with `role="dialog"`, which
 * takes `tabIndex={-1}` so it can hold focus as it opens.
 */
export function useModalDialog<T extends HTMLElement = HTMLDivElement>({ onClose, canClose = true }: {
  onClose: () => void
  canClose?: boolean
}) {
  const ref = useRef<T>(null)

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement && document.activeElement !== document.body
      ? document.activeElement
      : null
    ref.current?.focus()
    return () => {
      if (opener?.isConnected) opener.focus()
    }
  }, [])

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      if (!canClose) return
      event.stopPropagation()
      onClose()
      return
    }
    if (ref.current) trapTab(event, ref.current)
  }

  return { ref, onKeyDown }
}
