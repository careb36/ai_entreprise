import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useLocation } from 'react-router-dom'

const ITEM = '[role="menuitem"]'

/**
 * The menu's items a person can see: one hidden at this width (the phone-only
 * language item, `md:hidden`) draws no box and is skipped by the arrows.
 * Where nothing has layout (a test's DOM), every item counts.
 */
export function shownItems(menu: HTMLElement): HTMLElement[] {
  const items = Array.from(menu.querySelectorAll<HTMLElement>(ITEM))
  const shown = items.filter(item => item.getClientRects().length > 0)
  return shown.length > 0 ? shown : items
}

/**
 * A button that opens a menu (the WAI-ARIA menu button pattern): ArrowDown on
 * the button opens it on its first item, arrows, Home and End move between
 * items, Escape closes it and gives focus back to the button, and an outside
 * click or a new route closes it.
 */
export function useMenuButton(id: string) {
  const [open, setOpen] = useState(false)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const location = useLocation()

  useEffect(() => setOpen(false), [location])

  useEffect(() => {
    if (!open) return
    if (menuRef.current) shownItems(menuRef.current)[0]?.focus()
    const close = (event: PointerEvent) => {
      const target = event.target as Node
      if (!menuRef.current?.contains(target) && !buttonRef.current?.contains(target)) setOpen(false)
    }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [open])

  const close = useCallback((refocus: boolean) => {
    setOpen(false)
    if (refocus) buttonRef.current?.focus()
  }, [])

  const buttonProps = {
    ref: buttonRef,
    type: 'button' as const,
    'aria-haspopup': 'menu' as const,
    'aria-expanded': open,
    'aria-controls': open ? id : undefined,
    onClick: () => setOpen(value => !value),
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault()
        setOpen(true)
      }
      if (event.key === 'Escape' && open) {
        // Only the menu closes, not a drawer around it.
        event.stopPropagation()
        close(true)
      }
    },
  }

  const menuProps = {
    ref: menuRef,
    id,
    role: 'menu' as const,
    onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => {
      if (event.key === 'Escape') {
        // Only the menu closes, not a drawer around it (the phone sidebar).
        event.preventDefault()
        event.stopPropagation()
        close(true)
        return
      }
      if (event.key === 'Tab') {
        close(false)
        return
      }
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
      event.preventDefault()
      const items = shownItems(event.currentTarget)
      const current = items.indexOf(document.activeElement as HTMLElement)
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
        : (current + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length
      items[next]?.focus()
    },
  }

  return { open, close, buttonProps, menuProps }
}

/** Reads a JSON value the browser stored, or the fallback when storage is blocked or the value is bad. */
export function readStored<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key)
    return raw === null ? fallback : { ...fallback, ...JSON.parse(raw) }
  } catch {
    return fallback
  }
}

/** Stores a JSON value; a private window or blocked storage only loses the preference. */
export function writeStored(key: string, value: unknown) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // The preference is a convenience: the shell works without it.
  }
}
