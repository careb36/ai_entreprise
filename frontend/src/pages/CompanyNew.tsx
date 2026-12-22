// The "New company" wizard. Its steps, cards and state hooks live in ./companyNew/.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { useAppStore } from '../store/useAppStore'
import { useAuthStore } from '../store/useAuthStore'
import {
  errorDetail,
  isUnanswered,
  type DiscoverTeamAgent,
  type DiscoverTeamResponse,
  type InitCompanyResponse,
} from '../services/api'
import { gitChoiceFor, useFolderGitChoice } from '../components/GitWorkflowPanel'
import { remoteChoiceFor, useFolderRemoteChoice } from '../components/RemoteSyncChoice'
import { PendingInvitations } from '../components/PendingInvitations'
import { SYNC_DONE } from '../services/baseSync'
import {
  useCapabilities,
  useModels,
  useDiscoverTeam,
  useInitCompany,
} from '../hooks/useQueries'
import { DEFAULT_PERMISSIONS, STEPS } from './companyNew/constants'
import type { ModelInfo, Permissions } from './companyNew/types'
import { StepIndicator } from './companyNew/StepIndicator'
import { useProjectFolder } from './companyNew/useProjectFolder'
import { useSlow } from './companyNew/useSlow'
import { useTeamDrafts } from './companyNew/useTeamDrafts'
import { ProjectStep } from './companyNew/ProjectStep'
import { CompanyStep } from './companyNew/CompanyStep'
import { AutonomyStep } from './companyNew/AutonomyStep'
import { PermissionsStep } from './companyNew/PermissionsStep'
import { TeamStep } from './companyNew/TeamStep'
import { ReviewStep } from './companyNew/ReviewStep'
import { ImportCompany } from './companyNew/ImportCompany'
import { AccessNotice, PageHeader } from '../components/ui'

/**
 * The New company page. Where the instance does not let this person create a
 * company (issue #952), it says who can, above the invitations they have.
 */
export default function CompanyNew() {
  const { t } = useTranslation()
  if (useAuthStore(state => state.canCreateCompany)) return <CompanyWizard />
  return (
    <div className="page-container-reading space-y-4">
      <PageHeader title={t('companyNew.newFactory')} />
      <PendingInvitations />
      <AccessNotice>{t('companyNew.notAllowed')}</AccessNotice>
    </div>
  )
}

function CompanyWizard() {
  const { t, i18n } = useTranslation()
  const steps = STEPS.map(step => t(`companyNew.steps.${step}`, { defaultValue: step }))
  const navigate = useNavigate()
  const setCompany = useAppStore(state => state.setCompany)

  const [step, setStep] = useState(0)
  // Step 0 — Project
  const folder = useProjectFolder()
  const { projectPath, setProjectPath, discoveryResult, setDiscoveryResult, inspected, setInspected, inspectPath, folderMissing } = folder

  // Step 1 — Company
  const [companyName, setCompanyName] = useState('')
  const [companyDesc, setCompanyDesc] = useState('')
  const [scopeSize, setScopeSize] = useState<'S' | 'M' | 'L'>('M')
  const [timezone, setTimezone] = useState('UTC')

  // Step 2 — Autonomy
  const [autonomyLevel, setAutonomyLevel] = useState(2)
  const [startNow, setStartNow] = useState(false)
  const [gitChoice, setGitChoice] = useFolderGitChoice(inspected?.path ?? projectPath.trim()) // null: as the folder's inspection observed
  // The forge policy and "Bring my local copy up to date" (issue #745); null: fetch when the folder has a remote.
  const [remoteChoice, setRemoteChoice] = useFolderRemoteChoice(inspected?.path ?? projectPath.trim())
  const { data: capabilities } = useCapabilities()

  // Step 3 — Permissions
  const [permissions, setPermissions] = useState<Permissions>(DEFAULT_PERMISSIONS)

  // Step 4 — Team
  const { agents, setAgents, addAgent, removeAgent, updateAgent } = useTeamDrafts(t)

  // Available LLM models — fetched dynamically from the proxy via backend
  const { data: modelsData } = useModels()
  const availableModels = (modelsData?.models || []) as ModelInfo[]

  const discoverTeamMutation = useDiscoverTeam()
  const initCompanyMutation = useInitCompany()

  // Global
  const loading = initCompanyMutation.isPending
  const slow = useSlow(loading)
  const failure = discoverTeamMutation.error ?? initCompanyMutation.error
  const mutationError = failure ? errorDetail(failure) : null
  // No answer came back: the company may exist, so the list is where to look before trying again.
  const outcomeUnknown = isUnanswered(initCompanyMutation.error)

  // ── Discover ──────────────────────────────────────────────────────────────

  const handleDiscover = async () => {
    let path = projectPath.trim()
    if (!path || discoverTeamMutation.isPending) return
    if (inspected?.path !== path) {
      // An inspection error (e.g. 503, daemon down) does not block scanning a typed path.
      const outcome = await inspectPath(path)
      if (outcome.kind === 'stale') return
      if (outcome.kind === 'ok') {
        if (!outcome.result.exists || !outcome.result.is_dir) return
        path = outcome.result.path
      }
    } else if (folderMissing) {
      return
    }
    setDiscoveryResult(null)

    discoverTeamMutation.mutate({ companyId: null, projectPath: path }, {
      onSuccess: (response: DiscoverTeamResponse) => {
        if (response.project_path) setProjectPath(response.project_path)
        if (response.project) setInspected(response.project)
        setDiscoveryResult(response.detected_stack)
        if (response.detected_stack.name && !companyName) {
          setCompanyName(response.detected_stack.name)
        }
        if (response.suggested_team.length) {
          setAgents(response.suggested_team.map((a: DiscoverTeamAgent) => ({
            ...a,
            name: a.name ?? '',
            persona: a.persona ?? a.specialty ?? '',
            token_budget: a.token_budget ?? 1000000,
            model: a.model ?? '',
            system_prompt: a.system_prompt ?? '',
          })))
        }
      }
    })
  }

  // ── Permission helpers ────────────────────────────────────────────────────

  const updatePerm = (key: string, val: string) =>
    setPermissions(prev => ({ ...prev, [key]: val }))

  const handleSubmit = async () => {
    const { require_approval_deploy, require_approval_db_write, ...credPerms } = permissions
    const payload = {
      company_name: companyName.trim(),
      description: companyDesc,
      default_scope_size: scopeSize,
      autonomy_level: autonomyLevel,
      start_now: startNow && autonomyLevel > 1,
      timezone,
      agents,
      permissions: credPerms,
      governance: { require_approval_deploy, require_approval_db_write },
      project_path: projectPath.trim() || undefined,
      detected_stack: discoveryResult || undefined,
      ...gitChoiceFor(inspected, gitChoice),
      ...remoteChoiceFor(inspected, remoteChoice, capabilities?.forge_policy_max),
      // The documentation packs follow the creator's interface language; editable later.
      doc_language: (i18n.language ?? '').startsWith('es') ? 'es' as const : 'en' as const,
    }

    initCompanyMutation.mutate(payload, {
      onSuccess: (response: InitCompanyResponse) => {
        const companyId = response.company_id
        setCompany(companyId, companyName.trim())
        // The local copy was not brought up to date: the company exists, and the daemon said why.
        const sync = response.base_sync
        if (sync && !SYNC_DONE.includes(sync.outcome)) {
          alert(t('remoteSync.refused', {
            outcome: t(`remoteSync.outcomes.${sync.outcome}`, { defaultValue: sync.outcome }),
            reason: sync.reason ?? '',
          }))
        }
        // No foundation sprint was planned (the daemon observed an existing
        // repository with code, or the request declined it): say why, then
        // land on the sprint list instead of a sprint that does not exist.
        const sprintId = response.sprint_id
        const target = sprintId != null ? `/sprints/${sprintId}` : '/sprints'
        if (sprintId == null) {
          const outcome = response.foundation_sprint
          alert(t(`companyNew.foundationOutcome.${outcome?.reason ?? ''}`, {
            defaultValue: outcome?.detail ?? t('companyNew.foundationOutcome.unknown'),
          }))
        }
        navigate(target)
        setTimeout(() => {
          if (!window.location.pathname.startsWith(target)) {
            window.location.href = target
          }
        }, 1000)
        useAuthStore.getState().loadMe().catch(() => {})
      },
      onError: (error: unknown) => {
        console.error('Init company failed:', error)
        if (isUnanswered(error)) return // said beside the button, with where to look
        alert(t('companyNew.initializationError', { message: errorDetail(error) || t('companyNew.unknownError') }))
      }
    })
  }

  // ── Validation ────────────────────────────────────────────────────────────

  const canProceed = () => {
    if (step === 0) return !discoverTeamMutation.isPending
    if (step === 1) return companyName.trim().length >= 2
    if (step === 4) return agents.length >= 1
    return true
  }

  // ── Step renderers ────────────────────────────────────────────────────────

  const STEP_RENDERERS = [
    () => (
      <ProjectStep folder={folder} discoveryResult={discoveryResult} discoverPending={discoverTeamMutation.isPending}
        handleDiscover={handleDiscover} mutationError={mutationError} />
    ),
    () => (
      <CompanyStep companyName={companyName} setCompanyName={setCompanyName} companyDesc={companyDesc}
        setCompanyDesc={setCompanyDesc} scopeSize={scopeSize} setScopeSize={setScopeSize}
        timezone={timezone} setTimezone={setTimezone} />
    ),
    () => <AutonomyStep autonomyLevel={autonomyLevel} setAutonomyLevel={setAutonomyLevel} />,
    () => (
      <PermissionsStep autonomyLevel={autonomyLevel} permissions={permissions} updatePerm={updatePerm}
        setPermissions={setPermissions} />
    ),
    () => (
      <TeamStep discoveryResult={discoveryResult} agents={agents} addAgent={addAgent} updateAgent={updateAgent}
        removeAgent={removeAgent} availableModels={availableModels} />
    ),
    () => (
      <ReviewStep companyName={companyName} companyDesc={companyDesc} scopeSize={scopeSize} timezone={timezone}
        autonomyLevel={autonomyLevel} startNow={startNow} setStartNow={setStartNow} inspected={inspected}
        gitChoice={gitChoice} setGitChoice={setGitChoice} remoteChoice={remoteChoice} setRemoteChoice={setRemoteChoice}
        permissions={permissions} agents={agents}
        availableModels={availableModels} mutationError={mutationError} loading={loading}
        slow={slow} outcomeUnknown={outcomeUnknown}
        handleSubmit={handleSubmit} setStep={setStep} />
    ),
  ]

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div className="page-container-reading space-y-4">
      <PageHeader title={t('companyNew.newFactory')} subtitle={t('companyNew.wizardDescription')} />

      {/* Invited to a company already? Join it instead of creating one. */}
      <PendingInvitations />

      {/* Or start from a file made by another company's export (issue #774). */}
      <ImportCompany onOpen={(companyId, name) => {
        setCompany(companyId, name)
        useAuthStore.getState().loadMe().catch(() => {})
        navigate('/agents')
      }} />

      <div className="panel">
        <div className="border-b border-surface-700 px-4 py-3">
          <StepIndicator current={step} steps={steps} />
        </div>

        <div className="p-4 sm:p-5">
          {STEP_RENDERERS[step]()}
        </div>

        {/* Navigation */}
        <div className="flex items-center justify-between gap-3 border-t border-surface-700 px-4 py-3">
          <button type="button" onClick={() => setStep(s => s - 1)}
            disabled={step === 0}
            className="btn-tool border border-surface-700 disabled:opacity-40">
            ← {t('companyNew.back')}
          </button>

          <span className="text-meta tabular-nums">{step + 1} / {STEPS.length}</span>

          {step < STEPS.length - 1 ? (
            <button type="button" onClick={() => setStep(s => s + 1)}
              disabled={!canProceed()}
              className="btn-primary btn-sm h-8">
              {t('companyNew.next')} →
            </button>
          ) : <span aria-hidden="true" className="w-20" />}
        </div>
      </div>
    </div>
  )
}
