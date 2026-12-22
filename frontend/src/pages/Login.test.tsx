import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import i18n from 'i18next'
import es from '../i18n/es.json'
import Login from './Login'
import Register from './Register'
import { useAuthStore } from '../store/useAuthStore'
import { useAppStore } from '../store/useAppStore'
import { queryClient } from '../lib/queryClient'

const { mockApi, MockApiError } = vi.hoisted(() => {
  class MockApiError extends Error {
    constructor(public status: number, message: string, _detail?: string, public data?: unknown) {
      super(message)
    }
  }
  return {
    MockApiError,
    mockApi: {
      login: vi.fn(),
      register: vi.fn(),
      me: vi.fn(),
      logout: vi.fn().mockResolvedValue(undefined),
      capabilities: vi.fn(),
    },
  }
})

vi.mock('../services/api', () => ({
  api: mockApi,
  ApiError: MockApiError,
  setCsrfToken: () => {},
  setSessionHooks: () => {},
}))

function CurrentPath() {
  const location = useLocation()
  return <output data-testid="current-path">{location.pathname}{location.search}{location.hash}</output>
}

function renderLogin(initialEntry = '/login') {
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />
          <Route path="/target" element={<CurrentPath />} />
          <Route path="/" element={<CurrentPath />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('login and registration', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    queryClient.clear()
    mockApi.capabilities.mockResolvedValue({ registration_mode: 'open', registration_open: true, password_min_length: 8 })
    useAuthStore.getState().logout()
    useAuthStore.setState({ meLoaded: false, loadingMe: false, profileError: null })
    useAppStore.getState().setActiveSprint(null)
  })

  it.each(['/login', '/register'])('redirects signed-in visitors from %s to their safe return path', async path => {
    useAuthStore.setState({ expiresAt: Date.now() + 60_000 })
    renderLogin(`${path}?from=${encodeURIComponent('/target?tab=mine#details')}`)

    expect(await screen.findByTestId('current-path')).toHaveTextContent('/target?tab=mine#details')
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
    expect(mockApi.login).not.toHaveBeenCalled()
    expect(mockApi.register).not.toHaveBeenCalled()
  })

  it.each([
    ['/login', undefined],
    ['/register', undefined],
    ['/login', '//example.com'],
    ['/register', '/\\example.com'],
    ['/login', '/register'],
    ['/register', '/login?from=/target'],
    ['/login', '/companies/select'],
  ])('redirects signed-in visitors home from %s with return path %s', async (path, from) => {
    useAuthStore.setState({ expiresAt: Date.now() + 60_000 })
    renderLogin(`${path}${from ? `?from=${encodeURIComponent(from)}` : ''}`)

    expect(await screen.findByTestId('current-path')).toHaveTextContent(/^\/$/)
  })

  it.each(['/login', '/register'])('keeps %s accessible with an expired token', path => {
    useAuthStore.setState({ expiresAt: Date.now() - 1 })
    renderLogin(path)

    expect(screen.getByLabelText('Password')).toBeInTheDocument()
  })

  it('stores the session and profile and navigates to the from destination', async () => {
    mockApi.login.mockResolvedValue({
      token_type: 'cookie',
      expires_in: 900,
      session_expires_in: 604800,
      csrf_token: 'csrf-value',
    })
    mockApi.me.mockResolvedValue({
      user_id: 8,
      email: 'a@example.com',
      full_name: 'Ada Lovelace',
      memberships: [],
    })
    renderLogin('/login?from=%2Ftarget%3Ftab%3Dmine')

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }))

    expect(await screen.findByTestId('current-path')).toHaveTextContent('/target?tab=mine')
    expect(useAuthStore.getState().expiresAt).not.toBeNull()
    expect(useAuthStore.getState().user).toEqual({
      user_id: 8,
      email: 'a@example.com',
      full_name: 'Ada Lovelace',
      support_admin: false,
    })
    expect(mockApi.me).toHaveBeenCalledOnce()
  })

  it('falls back home for a backslash-based cross-origin return path', async () => {
    mockApi.login.mockResolvedValue({
      token_type: 'cookie',
      expires_in: 900,
      session_expires_in: 604800,
      csrf_token: 'csrf-value',
    })
    mockApi.me.mockResolvedValue({
      user_id: 8,
      email: 'a@example.com',
      full_name: 'Ada Lovelace',
      memberships: [],
    })
    renderLogin('/login?from=%2F%5Cexample.com')

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }))

    expect(await screen.findByTestId('current-path')).toHaveTextContent('/')
  })

  it('shows an invalid-credentials error without populating the store', async () => {
    mockApi.login.mockRejectedValue(new MockApiError(401, 'Invalid email or password'))
    renderLogin()

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong' } })
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid email or password.')
    expect(useAuthStore.getState().expiresAt).toBeNull()
    expect(useAuthStore.getState().user).toBeNull()
  })

  it('says to wait when sign-in is rate limited (429)', async () => {
    mockApi.login.mockRejectedValue(new MockApiError(429, 'Too many sign-in attempts: try again later.'))
    renderLogin()

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong' } })
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Too many attempts. Please wait a minute and try again.',
    )
  })

  it('shows the dedicated not-configured message for a 503', async () => {
    mockApi.login.mockRejectedValue(new MockApiError(503, 'Service is starting up'))
    renderLogin()

    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Authentication is not configured on this server.',
    )
    expect(screen.getByRole('alert')).not.toHaveTextContent('Service is starting up')
  })

  it('navigates to login after successful registration', async () => {
    mockApi.register.mockResolvedValue({ status: 'accepted', detail: 'ok', email: 'new@example.com' })
    renderLogin('/register')

    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Grace Hopper' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create an account' }))

    await waitFor(() => expect(mockApi.register).toHaveBeenCalledWith({
      email: 'new@example.com',
      full_name: 'Grace Hopper',
      password: 'password',
    }))
    expect(await screen.findByText('If this email was not registered already, your account is ready. Log in to continue.')).toBeInTheDocument()
  })

  describe('who may register', () => {
    const TOKEN = ['invitation', 'link', 'value'].join('-')
    const INVITED = `from=${encodeURIComponent(`/invitations?token=${TOKEN}`)}`
    const mode = (registration_mode: string, registration_open = false) =>
      mockApi.capabilities.mockResolvedValue({ registration_mode, registration_open, password_min_length: 12 })

    it.each([
      ['invite', 'New accounts here need an invitation'],
      ['closed', 'This instance does not take registrations'],
    ])('explains on both pages why registration is not available (%s)', async (name, text) => {
      mode(name)
      const login = renderLogin()
      expect(await screen.findByText(new RegExp(text))).toBeInTheDocument()
      expect(screen.queryByRole('link', { name: 'Register' })).not.toBeInTheDocument()
      login.unmount()

      renderLogin('/register')
      expect(await screen.findByRole('status')).toHaveTextContent(text)
      expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
    })

    it('offers the first account of an empty instance, with the password rule', async () => {
      mode('invite', true)
      renderLogin('/register')
      expect(await screen.findByText(/first account of this instance/)).toBeInTheDocument()
      expect(screen.getByLabelText('Password')).toHaveAccessibleDescription(/At least 12 characters/)
    })

    it('leads an invitation link through registering and back to the invitation', async () => {
      mode('invite')
      mockApi.register.mockResolvedValue({ status: 'accepted', detail: 'ok', email: 'new@example.com' })
      renderLogin(`/login?${INVITED}`)
      expect(await screen.findByText(/Log in with the invited address/)).toBeInTheDocument()
      fireEvent.click(screen.getByRole('link', { name: 'Register' }))

      expect(await screen.findByText(/You are accepting an invitation/)).toBeInTheDocument()
      fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Grace Hopper' } })
      fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
      fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a long enough one' } })
      fireEvent.click(screen.getByRole('button', { name: 'Create an account' }))

      await waitFor(() => expect(mockApi.register).toHaveBeenCalledWith(
        expect.objectContaining({ email: 'new@example.com', invitation_token: TOKEN }),
      ))
      // Back on Login, still on the way to the invitation.
      expect(await screen.findByText(/your account is ready/)).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Register' })).toHaveAttribute('href', expect.stringContaining('invitations'))
    })

    it('says in words why the server refused the invitation', async () => {
      mode('invite')
      mockApi.register.mockRejectedValue(new MockApiError(403, 'refused', undefined, { code: 'invitation_invalid' }))
      renderLogin(`/register?${INVITED}`)
      await screen.findByText(/You are accepting an invitation/)
      fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Grace Hopper' } })
      fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'other@example.com' } })
      fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a long enough one' } })
      fireEvent.click(screen.getByRole('button', { name: 'Create an account' }))
      expect(await screen.findByRole('alert')).toHaveTextContent('This invitation cannot be used with this address')
    })
  })

  it('renders login labels in Spanish', async () => {
    i18n.addResourceBundle('es', 'translation', es, true, true)
    await i18n.changeLanguage('es')
    renderLogin()

    expect(screen.getByRole('heading', { name: 'Iniciar sesión' })).toBeInTheDocument()
    expect(screen.getByLabelText('Correo electrónico')).toBeInTheDocument()
    expect(screen.getByLabelText('Contraseña')).toBeInTheDocument()
    await i18n.changeLanguage('en')
  })
})
