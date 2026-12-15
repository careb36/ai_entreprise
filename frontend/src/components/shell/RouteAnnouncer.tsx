import { useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

/** How long a new page has to render its `<h1>` before focus goes to `<main>` instead. */
export const HEADING_WAIT_MS = 1000

const MAIN_ID = 'main-content'
/** The live region's id, for tests and the browser audit. */
export const ANNOUNCER_ID = 'route-announcer'
const FIELD = 'input, textarea, select, [contenteditable="true"]'

/**
 * Says a client-side route change the way a page load would (issue #858;
 * WCAG 2.2 SC 2.4.3 Focus Order, 4.1.3 Status Messages), after GOV.UK's
 * guidance for single-page apps and Gatsby's and Next.js's route announcers.
 * When the path changes, focus moves to the new page's `<h1>` in `<main>`
 * (or to `<main>` itself when the page has none within HEADING_WAIT_MS), and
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
 * Mounted once by AppLayout beside the frame, so it outlives the switch from
 * the sign-in frame to the signed-in shell.
 */
export function RouteAnnouncer() {
  const { pathname } = useLocation()
  const { t } = useTranslation()
  const [message, setMessage] = useState('')
  const previous = useRef(pathname)
  const interacted = useRef(false)
  const translate = useRef(t)
  translate.current = t

  useEffect(() => {
    const mark = () => { interacted.current = true }
    const events = ['pointerdown', 'keydown', 'click'] as const
    events.forEach(name => window.addEventListener(name, mark, true))
    return () => events.forEach(name => window.removeEventListener(name, mark, true))
  }, [])

  useEffect(() => {
    if (previous.current === pathname) return
    previous.current = pathname
    if (!interacted.current) return
    setMessage('')
    return settleRoute(page => setMessage(translate.current('shell.routeAnnouncement', { page })))
  }, [pathname])

  // No role="status": the page's own status messages keep that role to themselves.
  return <div id={ANNOUNCER_ID} aria-live="polite" aria-atomic="true" className="sr-only">{message}</div>
}

/**
 * Waits for the new page's `<h1>` (one task at least, so a closing dialog or
 * drawer has given focus back first), then moves focus and announces. Returns
 * the cancel for a path that changes again before then.
 */
function settleRoute(announce: (page: string) => void): () => void {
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
    if (!pageFocusedField) focusTarget(heading ?? current)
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

/** Focuses *target*; a heading takes `tabindex="-1"` only while it holds focus, so a click never lands on it later. */
function focusTarget(target: HTMLElement) {
  if (!target.hasAttribute('tabindex')) {
    target.setAttribute('tabindex', '-1')
    target.addEventListener('blur', () => target.removeAttribute('tabindex'), { once: true })
  }
  target.focus()
}
