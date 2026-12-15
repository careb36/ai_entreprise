// Settings → Appearance (issue #793, phase 8): System, Light or Dark, shown at
// once, kept per person in this browser, System following the operating
// system as it changes, and another person's choice when they sign in.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen, within } from '@testing-library/react'
import App from '../../App'
import { useAuthStore } from '../../store/useAuthStore'
import { useAppStore } from '../../store/useAppStore'
import { useThemeStore } from '../../store/useThemeStore'
import { STORAGE_KEY_THEME } from '../../lib/constants'
import { authenticate, installAppTestHooks, render } from '../../test/appFixtures'

installAppTestHooks()

const html = () => document.documentElement
const person = (user_id: number) => ({ user_id, email: `p${user_id}@example.com`, full_name: `Person ${user_id}`, support_admin: false })

/** A controllable `prefers-color-scheme: light`; returns a function that changes it and tells the listeners. */
function systemPrefersLight(initial: boolean) {
  let light = initial
  const listeners = new Set<() => void>()
  vi.stubGlobal('matchMedia', (query: string) => ({
    get matches() { return query === '(prefers-color-scheme: light)' ? light : false },
    media: query,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }))
  return (next: boolean) => act(() => { light = next; listeners.forEach(listener => listener()) })
}

function openAppearance(userId = 7) {
  authenticate()
  useAuthStore.setState({ user: person(userId) })
  window.history.replaceState(null, '', '/settings/appearance')
  render(<App />)
}

afterEach(() => {
  useThemeStore.setState({ choice: 'system', theme: 'dark', systemPrefersLight: false, stored: true })
})

describe('Settings → Appearance', () => {
  it('lists the page under Personal, for every member, and in the user menu', async () => {
    systemPrefersLight(false)
    openAppearance()
    expect(await screen.findByRole('heading', { level: 1, name: 'Appearance' })).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Settings sections' })
    const personal = within(nav).getByRole('heading', { name: 'Personal' }).closest<HTMLElement>('[role="group"]')!
    expect(within(personal).getByRole('link', { name: 'Appearance' })).toHaveAttribute('aria-current', 'page')
    fireEvent.click(screen.getByRole('button', { name: /your account/i }))
    expect(screen.getByRole('menuitem', { name: 'Appearance' })).toHaveAttribute('href', '/settings/appearance')
  })

  it('offers System, Light and Dark as one group, System checked by default', async () => {
    systemPrefersLight(false)
    openAppearance()
    const group = await screen.findByRole('group', { name: 'Theme' })
    const radios = within(group).getAllByRole('radio')
    expect(radios.map(radio => radio.closest('label')?.textContent)).toEqual([
      expect.stringContaining('System'), expect.stringContaining('Light'), expect.stringContaining('Dark'),
    ])
    expect(within(group).getByRole('radio', { name: 'System' })).toBeChecked()
    expect(screen.getByText('Your system asks for dark, so the page is dark.')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('shows a choice at once, keeps it for this person and says so', async () => {
    systemPrefersLight(false)
    openAppearance(7)
    fireEvent.click(await screen.findByRole('radio', { name: 'Light' }))
    expect(html()).toHaveAttribute('data-theme', 'light')
    expect(html().style.colorScheme).toBe('light')
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY_THEME) ?? '{}')).toEqual({ 7: 'light' })
    expect(screen.getByRole('status')).toHaveTextContent('Saved for you in this browser.')
    fireEvent.click(screen.getByRole('radio', { name: 'Dark' }))
    expect(html()).toHaveAttribute('data-theme', 'dark')
    expect(JSON.parse(localStorage.getItem(STORAGE_KEY_THEME) ?? '{}')).toEqual({ 7: 'dark' })
  })

  it('follows the operating system under System, as it changes, and not under an explicit choice', async () => {
    const setSystem = systemPrefersLight(true)
    openAppearance()
    await screen.findByRole('group', { name: 'Theme' })
    expect(html()).toHaveAttribute('data-theme', 'light')
    setSystem(false)
    expect(html()).toHaveAttribute('data-theme', 'dark')
    expect(screen.getByText('Your system asks for dark, so the page is dark.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'Light' }))
    setSystem(false)
    expect(html()).toHaveAttribute('data-theme', 'light')
    expect(screen.queryByText(/Your system asks for/)).not.toBeInTheDocument()
  })

  it('says so when the browser will not keep the choice, and still shows it', async () => {
    systemPrefersLight(false)
    const setItem = Storage.prototype.setItem
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key: string, value: string) {
      if (key === STORAGE_KEY_THEME) throw new DOMException('full', 'QuotaExceededError')
      setItem.call(this, key, value)
    })
    openAppearance()
    fireEvent.click(await screen.findByRole('radio', { name: 'Light' }))
    expect(html()).toHaveAttribute('data-theme', 'light')
    expect(screen.getByRole('status')).toHaveTextContent('This browser would not keep the choice')
  })

  it('shows each person their own choice when someone else signs in', async () => {
    systemPrefersLight(false)
    localStorage.setItem(STORAGE_KEY_THEME, JSON.stringify({ 7: 'light', 8: 'dark' }))
    openAppearance(7)
    expect(await screen.findByRole('radio', { name: 'Light' })).toBeChecked()
    expect(html()).toHaveAttribute('data-theme', 'light')
    act(() => { useAuthStore.setState({ user: person(8) }) })
    expect(screen.getByRole('radio', { name: 'Dark' })).toBeChecked()
    expect(html()).toHaveAttribute('data-theme', 'dark')
  })

  it('needs no company: the theme is the person’s, not the company’s', async () => {
    systemPrefersLight(false)
    openAppearance()
    act(() => { useAppStore.setState({ companyId: null, companyName: null }) })
    expect(await screen.findByRole('group', { name: 'Theme' })).toBeInTheDocument()
  })
})
