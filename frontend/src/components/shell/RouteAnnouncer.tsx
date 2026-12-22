import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

/** How long a new page has to render its `<h1>` before focus goes to `<main>` instead. */
export const HEADING_WAIT_MS = 1000

const MAIN_ID = 'main-content'
/** The live region's id, for tests and the browser audit. */
export const ANNOUNCER_ID = 'route-announcer'
const FIELD = 'input, textarea, select, [contenteditable="true"]'
/** The attribute on the heading the announcer focused: `visible` shows the focus ring, `hidden` does not. */
export const ROUTE_FOCUS_ATTRIBUTE = 'data-route-focus'

type Modality = 'keyboard' | 'pointer'

/**
 * Says a client-side route change the way a page load would (issue #858;
 * WCAG 2.2 SC 2.4.3 Focus Order, 4.1.3 Status Messages), after GOV.UK's
 * guidance for single-page apps and Gatsby's and Next.js's route announcers.
 * When the path changes, focus moves to the new page's `<h1>` in `<main>`
 * (or to `<main>` itself when the page has none within HEADING_WAIT_MS;
 * a link into a section of the page moves to that section's heading), and
 * the page's name is announced in a polite live region that is always in the
 * page, so the region exists before its message does.
 *
 * Nothing moves or is announced on the first load, nor for the redirects that
 * load makes before the person has pressed or clicked anything, nor when only
 * the query string or the hash changes (a filter, a hash link, the skip link,
 * which targets `<main id="main-content">` itself). Focus stays where the
 * page or the pattern put it: on a tab (the WAI-ARIA Tabs pattern keeps it
 * there, as the sprint's tabs do) or on a field the new page focused.
 *
 * The focused heading shows the focus ring (SC 2.4.7, 2.4.13; issue #867)
 * with `:focus-visible` semantics, as the HTML standard and the WICG
 * focus-visible heuristic define them for a focus moved by script: it shows
 * when the route change came from the keyboard (or from no input at all, such
 * as the browser's back button), and stays hidden when it came from a mouse,
 * pen or touch press. Browsers apply that rule to programmatic focus each in
 * their own way, so the announcer marks the heading itself
 * (`data-route-focus`, styled in `styles/index.css`).
 *
 * Mounted once by AppLayout beside the frame, so it outlives the switch from
 * the sign-in frame to the signed-in shell.
 */
export function RouteAnnouncer() {
  const { pathname } = useLocation()
  const { t } = useTranslation()
  const [message, setMessage] = useState('')
  const previous = useRef(pathname)
  const interacted = useRef(false)
  // The last input that could have changed the route; a click from Enter or Space follows a keydown and changes nothing.
  const modality = useRef<Modality | null>(null)
  const translate = useRef(t)
  translate.current = t

  useEffect(() => {
    const mark = (next: Modality | null) => () => {
      interacted.current = true
      if (next) modality.current = next
      const focused = document.activeElement
      // A press on the heading itself hides its ring, as `:focus-visible` would.
      if (next === 'pointer' && focused?.hasAttribute(ROUTE_FOCUS_ATTRIBUTE)) focused.setAttribute(ROUTE_FOCUS_ATTRIBUTE, 'hidden')
    }
    const listeners = [['pointerdown', mark('pointer')], ['keydown', mark('keyboard')], ['click', mark(null)]] as const
    listeners.forEach(([name, listener]) => window.addEventListener(name, listener, true))
    return () => listeners.forEach(([name, listener]) => window.removeEventListener(name, listener, true))
  }, [])

  useEffect(() => {
    if (previous.current === pathname) return
    previous.current = pathname
    if (!interacted.current) return
    setMessage('')
    return settleRoute(
      page => setMessage(translate.current('shell.routeAnnouncement', { page })),
      modality.current !== 'pointer',
    )
  }, [pathname])

  // No role="status": the page's own status messages keep that role to themselves.
  return <div id={ANNOUNCER_ID} aria-live="polite" aria-atomic="true" className="sr-only">{message}</div>
}

/**
 * Waits for the new page's `<h1>` (one task at least, so a closing dialog or
 * drawer has given focus back first), then moves focus and announces. Returns
 * the cancel for a path that changes again before then.
 */
function settleRoute(announce: (page: string) => void, showRing: boolean): () => void {
  const main = document.getElementById(MAIN_ID)
  let done = false
  const finish = () => {
    if (done) return
    done = true
    stop()
    const current = document.getElementById(MAIN_ID)
    if (!current) return
    const heading = current.querySelector('h1')
    const active = document.activeElement
    if (active?.closest('[role="tablist"]')) return
    const pageFocusedField = active instanceof HTMLElement && current.contains(active) && active.matches(FIELD)
    const section = sectionOf(window.location.hash, current)
    if (!pageFocusedField) focusTarget(section?.querySelector<HTMLElement>('h2, h3') ?? heading ?? current, showRing)
    section?.scrollIntoView()
    announce(heading?.textContent?.trim() || document.title)
  }
  const observer = new MutationObserver(() => {
    if (document.getElementById(MAIN_ID)?.querySelector('h1')) finish()
  })
  if (main) observer.observe(main, { childList: true, subtree: true })
  const soon = window.setTimeout(() => {
    if (document.getElementById(MAIN_ID)?.querySelector('h1')) finish()
  }, 0)
  const latest = window.setTimeout(finish, HEADING_WAIT_MS)
  function stop() {
    observer.disconnect()
    window.clearTimeout(soon)
    window.clearTimeout(latest)
  }
  return () => {
    done = true
    stop()
  }
}

/** The part of the new page a link named (`/sprints#plan-sprint`): the router changes the page, but never scrolls to it. */
function sectionOf(hash: string, main: HTMLElement): HTMLElement | null {
  const section = hash.length > 1 ? document.getElementById(hash.slice(1)) : null
  return section !== main && main.contains(section) ? section : null
}

/**
 * Focuses *target*; a heading takes `tabindex="-1"` only while it holds focus, so a click never lands on it later,
 * and the mark that shows or hides its focus ring only as long.
 */
function focusTarget(target: HTMLElement, showRing: boolean) {
  const borrowed = !target.hasAttribute('tabindex')
  if (borrowed) target.setAttribute('tabindex', '-1')
  target.setAttribute(ROUTE_FOCUS_ATTRIBUTE, showRing ? 'visible' : 'hidden')
  target.addEventListener('blur', () => {
    if (borrowed) target.removeAttribute('tabindex')
    target.removeAttribute(ROUTE_FOCUS_ATTRIBUTE)
  }, { once: true })
  target.focus()
}
