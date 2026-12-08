import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type SsoConnectionInput } from '../services/api'

const ssoKey = (companyId: number | null) => ['sso', companyId] as const

/** The company's SSO connection, for its Owners. */
export function useSsoSettings(companyId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: ssoKey(companyId),
    queryFn: () => api.getSso(companyId as number),
    enabled: enabled && companyId !== null,
  })
}

export function useSaveSso(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (data: SsoConnectionInput) => api.saveSso(companyId as number, data),
    onSuccess: () => client.invalidateQueries({ queryKey: ssoKey(companyId) }),
  })
}

export function useTestSso(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.testSso(companyId as number),
    onSuccess: () => client.invalidateQueries({ queryKey: ssoKey(companyId) }),
  })
}

/** Look a domain's TXT record up now; the settings are read again after. */
export function useCheckSsoDomain(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (domain: string) => api.checkSsoDomain(companyId as number, domain),
    onSuccess: () => client.invalidateQueries({ queryKey: ssoKey(companyId) }),
  })
}

export function useDeleteSso(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.deleteSso(companyId as number),
    onSuccess: () => client.invalidateQueries({ queryKey: ssoKey(companyId) }),
  })
}

const scimKey = (companyId: number | null) => ['sso', companyId, 'scim'] as const

/** The SCIM endpoint and the live token's dates (never its value), for an Owner. */
export function useScimSettings(companyId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: scimKey(companyId),
    queryFn: () => api.getScim(companyId as number),
    enabled: enabled && companyId !== null,
  })
}

/** Issue or rotate the SCIM token; the caller keeps the value it is shown once. */
export function useIssueScimToken(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.issueScimToken(companyId as number),
    onSuccess: () => client.invalidateQueries({ queryKey: scimKey(companyId) }),
  })
}

export function useRevokeScimToken(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () => api.revokeScimToken(companyId as number),
    onSuccess: () => client.invalidateQueries({ queryKey: scimKey(companyId) }),
  })
}
