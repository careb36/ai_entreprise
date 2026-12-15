import { API_BASE, fetchApi, type Http } from './client'
import type { LoginResponse } from './auth'

/** A company's identity provider, as the backend shows it: never the secret. */
export interface SsoConnection {
  id: number
  company_id: number
  slug: string
  preset: SsoPreset
  tenant: string | null
  issuer: string
  client_id: string
  has_client_secret: boolean
  allowed_domains: string[]
  default_role: 'Viewer' | 'Manager'
  auto_join: boolean
  enabled: boolean
  require_sso: boolean
  tested_at: string | null
  test_ok: boolean | null
  test_detail: string | null
  redirect_uri: string
  updated_at: string | null
}

export type SsoPreset = 'generic' | 'google' | 'entra'

export interface SsoSettings {
  connection: SsoConnection | null
  presets: SsoPreset[]
  redirect_uri: string
  owner_signed_in: boolean
  /** Each allowed domain's DNS verification (absent from older backends). */
  domains?: SsoDomain[]
}

/** An allowed domain's DNS verification: the TXT record to publish and the last check. */
export interface SsoDomain {
  domain: string
  status: 'verified' | 'grace' | 'unverified'
  record_name: string
  record_value: string
  legacy: boolean
  grace_until: string | null
  verified_at: string | null
  last_checked_at: string | null
  last_outcome: SsoDomainOutcome | null
}

export type SsoDomainOutcome = 'verified' | 'no_match' | 'not_found' | 'unavailable' | 'verified_elsewhere'

/** What one DNS check observed. */
export interface SsoDomainCheck {
  outcome: SsoDomainOutcome
  answer: string[]
  detail: string | null
  domain: SsoDomain
}

export interface SsoConnectionInput {
  slug: string
  preset: SsoPreset
  tenant?: string | null
  issuer?: string | null
  client_id: string
  /** Omitted (undefined) keeps the stored secret; an empty string clears it. */
  client_secret?: string
  allowed_domains: string[]
  default_role: 'Viewer' | 'Manager'
  auto_join: boolean
  enabled: boolean
  require_sso: boolean
}

export interface SsoTestResult {
  ok: boolean
  detail: string
  observed: Record<string, unknown>
  connection: SsoConnection
}

/** One of the signed-in person's own identities (the subject is never shown). */
export interface SsoIdentity {
  id: number
  company_id: number | null
  company_name: string | null
  email: string | null
  linked_at: string | null
  last_login_at: string | null
}

/** The person's identities, the companies they can still link, and whether they have a password. */
export interface MySsoIdentities {
  identities: SsoIdentity[]
  linkable: { company_id: number; company_name: string; preset: SsoPreset }[]
  has_password: boolean
}

/**
 * Where the browser goes to sign in with SSO: a full-page navigation, since
 * the backend sets a cookie and redirects to the identity provider.
 * `key` is the company's SSO name, an email or a domain.
 */
export function ssoStartUrl(key: string): string {
  return `${API_BASE}/v1/auth/sso/${encodeURIComponent(key.trim())}/start`
}

export const ssoEndpoints = (http: Http) => ({
  ssoExchange: (code: string) =>
    fetchApi<LoginResponse>('/v1/auth/sso/exchange', {
      method: 'POST',
      auth: false,
      once: true,
      body: JSON.stringify({ code }),
    }),

  getSso: (companyId: number) => http.get<SsoSettings>(`/v1/companies/${companyId}/sso`),

  saveSso: (companyId: number, data: SsoConnectionInput) =>
    http.put<SsoConnection>(`/v1/companies/${companyId}/sso`, data),

  testSso: (companyId: number) => http.post<SsoTestResult>(`/v1/companies/${companyId}/sso/test`),

  deleteSso: (companyId: number) => http.delete<void>(`/v1/companies/${companyId}/sso`),

  getMySsoIdentities: () => http.get<MySsoIdentities>('/v1/auth/sso/identities'),

  /** Begin linking at a company's connection; the browser then goes to the returned URL. */
  startSsoLink: (companyId: number) =>
    http.post<{ authorization_url: string }>('/v1/auth/sso/link/start', { company_id: companyId }),

  unlinkMySsoIdentity: (identityId: number) =>
    http.delete<{ unlinked: boolean }>(`/v1/auth/sso/identities/${identityId}`),

  checkSsoDomain: (companyId: number, domain: string) =>
    http.post<SsoDomainCheck>(`/v1/companies/${companyId}/sso/domains/${encodeURIComponent(domain)}/check`),

  getScim: (companyId: number) => http.get<ScimSettings>(`/v1/companies/${companyId}/sso/scim`),

  /** Issue the connection's SCIM token, revoking the live one; the value is in this answer only. */
  issueScimToken: (companyId: number) => http.post<IssuedScimToken>(`/v1/companies/${companyId}/sso/scim/token`),

  revokeScimToken: (companyId: number) => http.delete<void>(`/v1/companies/${companyId}/sso/scim/token`),
})

/** The live SCIM token's dates: never its value or hash. */
export interface ScimToken {
  id: number
  created_by: string | null
  created_at: string | null
  last_used_at: string | null
}

/** What the identity provider is given: the endpoint, and whether a token is live. */
export interface ScimSettings {
  base_url: string
  token: ScimToken | null
}

/** A token just issued: `value` is shown once and never stored by the UI. */
export interface IssuedScimToken extends ScimSettings {
  token: ScimToken
  value: string
}
