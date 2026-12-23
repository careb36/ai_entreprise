// The backend's client, one module per domain under ./api/. This file keeps
// the single `api` object and every name callers already import.
import { createHttp } from './api/client'
import { agentEndpoints } from './api/agents'
import { agentRevisionEndpoints } from './api/agentRevisions'
import { routineEndpoints } from './api/routines'
import { analyticsEndpoints } from './api/analytics'
import { benchEndpoints } from './api/bench'
import { authEndpoints } from './api/auth'
import { chatEndpoints } from './api/chat'
import { boardNoteEndpoints } from './api/boardNotes'
import { companyEndpoints } from './api/companies'
import { companyImportEndpoints } from './api/companyImport'
import { companyExportEndpoints } from './api/companyExport'
import { evidenceEndpoints } from './api/evidence'
import { findingEndpoints } from './api/findings'
import { githubEndpoints } from './api/github'
import { invitationEndpoints } from './api/invitations'
import { memoryEndpoints } from './api/memory'
import { messageEndpoints } from './api/messages'
import { notificationEndpoints } from './api/notifications'
import { progressEndpoints } from './api/progress'
import { sprintEndpoints } from './api/sprints'
import { ssoEndpoints } from './api/sso'
import { ssoGroupEndpoints } from './api/ssoGroups'
import { supportEndpoints } from './api/support'
import { systemEndpoints } from './api/system'
import { dutiesEndpoints } from './api/duties'
import { companyLimitsEndpoints } from './api/companyLimits'
import { companyStandardsEndpoints } from './api/companyStandards'
import { runWindowEndpoints } from './api/runWindow'
import { ownerActionEndpoints } from './api/ownerActions'
import { taskViewEndpoints } from './api/taskViews'
import { taskRelationEndpoints } from './api/taskRelations'
import { teamEndpoints } from './api/teams'
import { usageEndpoints } from './api/usage'
import { wikiEndpoints } from './api/wiki'
import { workspaceEndpoints } from './api/workspace'

export { codedText } from './api/errorText'
export { API_BASE, ApiError, errorDetail, fetchApi, fetchText, isClientError, isStillRunning, isUnanswered, pollEvery, setCsrfToken, setOnUnauthorized, setSessionHooks } from './api/client'
export { setOnRateLimited } from './api/rateLimit'
export type { SessionHooks } from './api/client'
export * from './api/agents'
export * from './api/agentRevisions'
export * from './api/routines'
export * from './api/analytics'
export * from './api/bench'
export * from './api/auth'
export * from './api/chat'
export * from './api/boardNotes'
export * from './api/companies'
export * from './api/companyImport'
export * from './api/companyExport'
export * from './api/evidence'
export * from './api/findings'
export * from './api/github'
export * from './api/invitations'
export * from './api/memory'
export * from './api/messages'
export * from './api/notifications'
export * from './api/progress'
export * from './api/sprints'
export * from './api/sso'
export * from './api/ssoGroups'
export * from './api/stream'
export * from './api/support'
export * from './api/system'
export * from './api/duties'
export * from './api/companyLimits'
export * from './api/companyStandards'
export * from './api/runWindow'
export * from './api/ownerActions'
export * from './api/taskViews'
export * from './api/taskRelations'
export * from './api/teams'
export * from './api/usage'
export * from './api/wiki'
export * from './api/workspace'

// ── Public API client ─────────────────────────────────────────────────────────

// One object: each domain's endpoints call the verbs through it, so replacing
// `api.get` (as a test spy does) reaches every endpoint built on it.
const http = createHttp()

const endpoints = {
  ...agentEndpoints(http),
  ...sprintEndpoints(http),
  ...authEndpoints(),
  ...systemEndpoints(http),
  ...companyEndpoints(http),
  ...companyImportEndpoints,
  ...companyExportEndpoints(http),
  ...invitationEndpoints(http),
  ...workspaceEndpoints(),
  ...messageEndpoints(http),
  ...boardNoteEndpoints(http),
  ...taskViewEndpoints(http),
  ...progressEndpoints(http),
  ...taskRelationEndpoints(http),
  ...evidenceEndpoints(http),
  ...analyticsEndpoints(http),
  ...memoryEndpoints(),
  ...supportEndpoints(http),
  ...githubEndpoints(http),
  ...ssoEndpoints(http),
  ...ssoGroupEndpoints(http),
  ...wikiEndpoints(http),
  ...chatEndpoints(http),
  ...teamEndpoints(http),
  ...usageEndpoints(http),
  ...dutiesEndpoints(http),
  ...runWindowEndpoints(http),
  ...ownerActionEndpoints(http),
  ...companyLimitsEndpoints(http),
  ...companyStandardsEndpoints(http),
  ...agentRevisionEndpoints(http),
  ...routineEndpoints(http),
  ...findingEndpoints(http),
  ...benchEndpoints(http),
  ...notificationEndpoints(http),
}

export const api = Object.assign(http, endpoints)
