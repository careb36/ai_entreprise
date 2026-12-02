import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../services/api'

const stateKey = (companyId: number | null) => ['company-standards', companyId] as const
const versionsKey = (companyId: number | null) => ['company-standards-versions', companyId] as const
const versionKey = (companyId: number | null, version: number | null) =>
  ['company-standards-version', companyId, version] as const

/** The company's standards in force and how they are measured (issue #700): any member reads them. */
export function useCompanyStandards(companyId: number | null) {
  return useQuery({
    queryKey: stateKey(companyId),
    queryFn: () => api.getCompanyStandards(companyId as number),
    enabled: companyId !== null,
  })
}

/** Every version, newest first, with who wrote, activated or ended it. */
export function useStandardsVersions(companyId: number | null) {
  return useQuery({
    queryKey: versionsKey(companyId),
    queryFn: () => api.listStandardsVersions(companyId as number),
    enabled: companyId !== null,
  })
}

/** One version with its standards and its dry run, read when a person opens it. */
export function useStandardsVersion(companyId: number | null, version: number | null) {
  return useQuery({
    queryKey: versionKey(companyId, version),
    queryFn: () => api.getStandardsVersion(companyId as number, version as number),
    enabled: companyId !== null && version !== null,
  })
}

type Action =
  | { kind: 'import' }
  | { kind: 'migrate' }
  | { kind: 'activate'; version: number; reason?: string }
  | { kind: 'reject'; version: number }
  | { kind: 'deactivate' }
  | { kind: 'tolerance'; value: number | null }

/** Every change: the backend decides who may (a Manager imports, a signed-in Owner decides) and audits it. */
export function useStandardsAction(companyId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (action: Action): Promise<unknown> => {
      const id = companyId as number
      switch (action.kind) {
        case 'import': return api.importStandards(id)
        case 'migrate': return api.migrateEveryDelivery(id)
        case 'activate': return api.activateStandards(id, action.version, action.reason)
        case 'reject': return api.rejectStandards(id, action.version)
        case 'deactivate': return api.deactivateStandards(id)
        case 'tolerance': return api.setStandardsTolerance(id, action.value)
      }
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: stateKey(companyId) })
      void client.invalidateQueries({ queryKey: versionsKey(companyId) })
      void client.invalidateQueries({ queryKey: ['company-standards-version', companyId] })
    },
  })
}
