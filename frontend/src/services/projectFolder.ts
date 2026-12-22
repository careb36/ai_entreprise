/**
 * The folder a company's agents write to (`routers/project_folder.py`): what is
 * recorded, the work that holds it and the daemon's check of it. Every member
 * reads it; a Manager changes it.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api, fetchApi, type WorkspaceInspection } from './api'

export interface FolderSprint {
  id: number
  name: string
  /** How many of its tasks already ran in the folder. */
  tasks: number
}

export interface FolderCheck {
  /** `refused`: the daemon answered that it will not use the folder, with its reason. */
  state: 'observed' | 'refused' | 'unknown'
  reason: string | null
  project: WorkspaceInspection | null
}

export interface ProjectFolderState {
  company_id: number
  path: string | null
  running: FolderSprint[]
  open_work: FolderSprint[]
  check: FolderCheck | null
}

/** Whether work in the current folder held the change back (a 409). */
export function isFolderHeld(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409
}

const path = (companyId: number) => `/v1/companies/${companyId}/project_folder`
const key = (companyId: number) => ['project-folder', companyId] as const

export function useCompanyFolder(companyId: number) {
  return useQuery({
    queryKey: key(companyId),
    queryFn: () => api.get<ProjectFolderState>(path(companyId), { check: 'true' }),
  })
}

export function useSetCompanyFolder(companyId: number) {
  const client = useQueryClient()
  return useMutation({
    // A 503 means that no daemon could check it: never resent.
    mutationFn: (body: { path: string; leave_open_work: boolean }) =>
      fetchApi<ProjectFolderState & { changed: boolean; git_workflow: boolean }>(path(companyId), {
        method: 'PUT', body: JSON.stringify(body), once: true,
      }),
    onSuccess: data => {
      client.setQueryData(key(companyId), data)
      // The Git workflow and its base follow the folder.
      void client.invalidateQueries({ queryKey: ['company', companyId, 'git'] })
    },
    onError: error => {
      if (isFolderHeld(error)) void client.invalidateQueries({ queryKey: key(companyId) })
    },
  })
}
