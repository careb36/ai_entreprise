import { useCapabilities } from '../../hooks/useQueries'
import { safeReturnPath } from '../../lib/returnPath'

/** The token of the invitation link the person came from (`/invitations?token=…`), if any. */
export function invitationToken(from: string | null): string | null {
  const [path, query = ''] = safeReturnPath(from).split('?', 2)
  return path === '/invitations' ? new URLSearchParams(query.split('#', 1)[0]).get('token') : null
}

/**
 * Whether this person can create an account here, and why not (issue #952).
 * The backend decides (`REGISTRATION_MODE`); a backend that does not say
 * keeps the form, and its own answer.
 */
export function useRegistration(from: string | null) {
  const { data } = useCapabilities()
  const mode = data?.registration_mode
  const token = invitationToken(from)
  const openNow = mode === undefined || mode === 'open' || data?.registration_open === true
  return {
    token,
    /** Absent when the person can register; otherwise which explanation to show. */
    refused: openNow || (mode === 'invite' && token !== null)
      ? null
      : mode === 'closed' ? 'closed' as const : 'invite' as const,
    /** An empty instance: this account is its first. */
    first: mode === 'invite' && data?.registration_open === true && token === null,
    minLength: data?.password_min_length ?? 12,
  }
}

/** `/login` or `/register`, keeping where the person was going. */
export function authPath(path: '/login' | '/register', from: string | null, extra: Record<string, string> = {}): string {
  const query = new URLSearchParams({ ...extra, ...(from ? { from } : {}) }).toString()
  return query ? `${path}?${query}` : path
}
