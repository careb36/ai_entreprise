import { useCallback, useEffect, useState, type RefObject } from 'react'

/**
 * Whether a horizontally scrolling area has more to show on its left or its
 * right, for the fades that say so (the board's columns when the screen is too
 * narrow for all five). Re-read on scroll, on resize and when the content changes.
 */
export function useEdgeFades(ref: RefObject<HTMLElement>, deps: unknown[] = []) {
  const [fades, setFades] = useState({ left: false, right: false })
  const update = useCallback(() => {
    const el = ref.current
    if (!el) return
    const left = el.scrollLeft > 1
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 1
    setFades(current => current.left === left && current.right === right ? current : { left, right })
  }, [ref])

  useEffect(() => {
    const el = ref.current
    if (!el) return
    update()
    el.addEventListener('scroll', update, { passive: true })
    window.addEventListener('resize', update)
    // jsdom and older engines have no ResizeObserver: scroll and resize still update.
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    observer?.observe(el)
    if (el.firstElementChild) observer?.observe(el.firstElementChild)
    return () => {
      el.removeEventListener('scroll', update)
      window.removeEventListener('resize', update)
      observer?.disconnect()
    }
  }, [ref, update, ...deps])

  return fades
}
