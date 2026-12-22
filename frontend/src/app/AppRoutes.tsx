import type { ComponentType } from 'react'
import { Routes, Route, Navigate, useLocation, useParams } from 'react-router-dom'
import { useAppStore } from '../store/useAppStore'
import ProtectedRoute from '../components/ProtectedRoute'
import AgentSettings from '../pages/AgentSettings'
import Home from '../pages/Home'
import Sprints from '../pages/Sprints'
import CompanyNew from '../pages/CompanyNew'
import CompanySelect from '../pages/CompanySelect'
import Login from '../pages/Login'
import Register from '../pages/Register'
import { SprintWorkspace, sprintPath, type SprintTab } from '../pages/SprintWorkspace'
import { GovernancePanel } from '../components/GovernancePanel'
import { QuotaPanel } from '../components/QuotaPanel'
import MemorySearch from '../pages/MemorySearch'
import Evidence from '../pages/Evidence'
import EvidenceDetail from '../pages/EvidenceDetail'
import Generate from '../pages/Generate'
import NotFound from '../pages/NotFound'
import TaskDetails from '../pages/TaskDetails'
import CompanyMembers from '../pages/CompanyMembers'
import Invitations from '../pages/Invitations'
import Account from '../pages/Account'
import MyNotifications from '../pages/MyNotifications'
import CompanySso from '../pages/CompanySso'
import ChatApprovals from '../pages/ChatApprovals'
import CompanyTeams from '../pages/CompanyTeams'
import CompanyDuties from '../pages/CompanyDuties'
import CompanyFindingDetail from '../pages/CompanyFindingDetail'
import CompanyFindings from '../pages/CompanyFindings'
import Usage from '../pages/Usage'
import AuditAnchors from '../pages/AuditAnchors'
import ApiTokens from '../pages/ApiTokens'
import SecurityTests from '../pages/SecurityTests'
import { ResearchSettings, SandboxSettings } from '../pages/ExecutionSettings'
import McpServers from '../pages/McpServers'
import SelfImprovement from '../pages/SelfImprovement'
import Notifications from '../pages/Notifications'
import ProjectSettings from '../pages/ProjectSettings'
import AuditTrail from '../pages/AuditTrail'
import ModelCatalog from '../pages/ModelCatalog'
import Routines from '../pages/Routines'
import SsoComplete from '../pages/SsoComplete'
import GitHubIntegration from '../pages/GitHubIntegration'
import HelpDesk from '../pages/HelpDesk'
import Lineage from '../pages/Lineage'
import Procedures from '../pages/Procedures'
import Workflows from '../pages/Workflows'
import Documentation from '../pages/Documentation'
import Wiki from '../pages/Wiki'
import Settings from '../pages/Settings'
import { DangerZone, GeneralSettings } from '../pages/settings/CompanySettingsPages'
import { ProjectFolderSettings } from '../pages/settings/ProjectFolderSettings'
import { AppearanceSettings } from '../pages/settings/AppearanceSettings'
import { AutonomySettings, ModelsSettings, ProducersSettings, ProvidersSettings, RoutingSettings } from '../pages/settings/ModelSettingsPages'
import { CapabilitiesSettings, ForgeSettings, GitSettings, LimitsSettings, RunWindowSettings } from '../pages/settings/DeliverySettingsPages'
import { LEGACY_SETTINGS_ROUTES } from '../components/shell/settingsSections'
import Specifications from '../pages/Specifications'
import SpecificationDetail from '../pages/SpecificationDetail'
import ArchitectureDetail from '../pages/ArchitectureDetail'
import Bench from '../pages/Bench'
import OwnerActions from '../pages/OwnerActions'

// ── Legacy route redirects ────────────────────────────────────────────────────

function ActiveSprintRedirect({ tab }: { tab?: SprintTab }) {
  const activeSprintId = useAppStore(state => state.activeSprintId)
  return <Navigate to={activeSprintId ? sprintPath(activeSprintId, tab) : '/sprints'} replace />
}

function SprintParamRedirect({ tab }: { tab: SprintTab }) {
  const { id = '' } = useParams()
  return <Navigate to={sprintPath(encodeURIComponent(id), tab)} replace />
}

function LegacyTaskRedirect() {
  const { sprintId = '', taskId = '' } = useParams()
  return <Navigate to={`/sprints/${encodeURIComponent(sprintId)}/tasks/${encodeURIComponent(taskId)}`} replace />
}

/** An old settings route: its new page, with the same query and fragment (a GitHub callback keeps its parameters). */
function LegacySettingsRedirect({ to }: { to: string }) {
  const { search, hash } = useLocation()
  return <Navigate to={`${to}${search}${hash}`} replace />
}

/** The Settings area's pages, one per setting, by path (docs/contexts/frontend.md, Settings). */
const SETTINGS_PAGES: Record<string, ComponentType> = {
  general: GeneralSettings,
  folder: ProjectFolderSettings,
  project: ProjectSettings,
  providers: ProvidersSettings,
  models: ModelsSettings,
  routing: RoutingSettings,
  producers: ProducersSettings,
  autonomy: AutonomySettings,
  'model-catalog': ModelCatalog,
  'self-improvement': SelfImprovement,
  git: GitSettings,
  forge: ForgeSettings,
  'run-window': RunWindowSettings,
  limits: LimitsSettings,
  sandbox: SandboxSettings,
  research: ResearchSettings,
  'security-tests': SecurityTests,
  notifications: Notifications,
  chat: ChatApprovals,
  github: GitHubIntegration,
  mcp: McpServers,
  'api-tokens': ApiTokens,
  capabilities: CapabilitiesSettings,
  appearance: AppearanceSettings,
  danger: DangerZone,
}

// ── Routes ────────────────────────────────────────────────────────────────────

/** Every route of the application; all but sign-in sit behind ProtectedRoute. */
export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route path="/login/sso" element={<SsoComplete />} />
      <Route element={<ProtectedRoute />}>
        <Route path="/" element={<Home />} />
        <Route path="/sprints" element={<Sprints />} />
        <Route path="/sprints/:id" element={<SprintWorkspace />} />
        <Route path="/sprints/:id/:tab" element={<SprintWorkspace />} />
        <Route path="/sprints/:sprintId/tasks/:taskId" element={<TaskDetails />} />
        <Route path="/dashboard" element={<ActiveSprintRedirect />} />
        <Route path="/dashboard/analytics" element={<ActiveSprintRedirect tab="analytics" />} />
        <Route path="/analytics" element={<ActiveSprintRedirect tab="analytics" />} />
        <Route path="/workspace/:id" element={<SprintParamRedirect tab="live" />} />
        <Route path="/workspace/:id/live" element={<SprintParamRedirect tab="live" />} />
        <Route path="/workspace/:sprintId/task/:taskId" element={<LegacyTaskRedirect />} />
        <Route path="/sprint-ops/:id" element={<SprintParamRedirect tab="board" />} />
        <Route path="/companies/new" element={<CompanyNew />} />
        <Route path="/companies/select" element={<CompanySelect />} />
        <Route path="/company/quotas" element={<div className="page-container"><QuotaPanel /></div>} />
        <Route path="/company/members" element={<CompanyMembers />} />
        <Route path="/invitations" element={<Invitations />} />
        <Route path="/account" element={<Account />} />
        <Route path="/notifications" element={<MyNotifications />} />
        <Route path="/company/sso" element={<CompanySso />} />
        <Route path="/company/teams" element={<CompanyTeams />} />
        <Route path="/company/duties" element={<CompanyDuties />} />
        <Route path="/company/routines" element={<Routines />} />
        <Route path="/company/owner-actions" element={<OwnerActions />} />
        <Route path="/company/usage" element={<Usage />} />
        <Route path="/company/audit-anchors" element={<AuditAnchors />} />
        <Route path="/company/audit-trail" element={<AuditTrail />} />
        <Route path="/company/procedures" element={<Procedures />} />
        <Route path="/company/workflows" element={<Workflows />} />
        <Route path="/company/findings" element={<CompanyFindings />} />
        <Route path="/company/findings/:id" element={<CompanyFindingDetail />} />
        <Route path="/bench" element={<Bench />} />
        <Route path="/company/wiki" element={<Wiki />} />
        <Route path="/company/specifications" element={<Specifications />} />
        <Route path="/company/specifications/:id" element={<SpecificationDetail />} />
        <Route path="/company/specifications/:specId/architecture/new" element={<ArchitectureDetail />} />
        <Route path="/company/specifications/:specId/architectures/:id" element={<ArchitectureDetail />} />
        <Route path="/company/documentation" element={<Documentation />} />
        <Route path="/settings" element={<Settings />}>
          <Route index element={<Navigate to="general" replace />} />
          {Object.entries(SETTINGS_PAGES).map(([path, Page]) => <Route key={path} path={path} element={<Page />} />)}
          <Route path="*" element={<NotFound />} />
        </Route>
        {Object.entries(LEGACY_SETTINGS_ROUTES).map(([from, to]) => (
          <Route key={from} path={from} element={<LegacySettingsRedirect to={to} />} />
        ))}
        <Route path="/support" element={<HelpDesk />} />
        <Route path="/agents" element={<AgentSettings />} />
        <Route
          path="/governance"
          element={<div className="page-container"><GovernancePanel /></div>}
        />
        <Route path="/evidence" element={<Evidence />} />
        <Route path="/evidence/:runId" element={<EvidenceDetail />} />
        <Route path="/lineage" element={<Lineage />} />
        <Route path="/memory" element={<MemorySearch />} />
        <Route path="/generate" element={<Generate />} />
        <Route path="/task/:taskId" element={<TaskDetails />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}
