import { useEffect, useState } from 'react'

/** Below Tailwind's `md` (768px), where the sidebar is a drawer. */
export const PHONE_QUERY = '(max-width: 767.98px)'

function matchesPhone(): boolean {
  // Without matchMedia (a test's DOM) the drawer behaves as on a phone: it is
  // only ever opened from the phone-only menu button.
  return typeof window.matchMedia !== 'function' || window.matchMedia(PHONE_QUERY).matches
}

/** Whether the screen is phone-sized now, following a resize or rotation. */
export function useIsPhone(): boolean {
  const [phone, setPhone] = useState(matchesPhone)
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(PHONE_QUERY)
    const update = () => setPhone(query.matches)
    update()
    query.addEventListener?.('change', update)
    return () => query.removeEventListener?.('change', update)
  }, [])
  return phone
}

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * Keeps Tab and Shift+Tab inside *container* (the open phone drawer, a modal
 * dialog): from the last control Tab goes to the first, and from the first
 * Shift+Tab to the last. A dialog that holds focus itself (`tabIndex={-1}`,
 * as it opens) sends Shift+Tab to its last control too, never to the page.
 */
export function trapTab(event: React.KeyboardEvent, container: HTMLElement) {
  if (event.key !== 'Tab') return
  const all = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE))
  // Controls hidden at this width draw no box; a test's DOM has no layout at all.
  const shown = all.filter(el => el.getClientRects().length > 0)
  const controls = shown.length > 0 ? shown : all
  const active = document.activeElement
  if (controls.length === 0) {
    // Nothing to move to: focus stays on the container.
    if (active === container) event.preventDefault()
    return
  }
  const first = controls[0]
  const last = controls[controls.length - 1]
  if (event.shiftKey && (active === first || active === container || !container.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (active === last || !container.contains(active))) {
    event.preventDefault()
    first.focus()
  }
}
