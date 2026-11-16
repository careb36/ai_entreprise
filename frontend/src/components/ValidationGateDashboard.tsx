import { useState, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ShieldCheck,
  ShieldAlert,
  Clock,
  Code2,
  Terminal,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Cpu,
  ArrowRight,
  Filter,
  RefreshCw,
  FileCode,
  Shield,
  Activity,
  Layers,
  Bug
} from 'lucide-react'

export type GateNodeState =
  | 'idle'
  | 'generating'
  | 'ast_validation'
  | 'sandbox_execution'
  | 'validation_gate'
  | 'approved'
  | 'rejected'

export interface ArtifactClaim {
  artifact_id: string
  target_file: string
  language: string
  claimed_intent: string
  code_content: string
  dependencies: string[]
}

export interface ArtifactObservation {
  artifact_id: string
  is_valid: boolean
  security_flags: string[]
  errors: string[]
  execution_logs: string
  metrics?: {
    execution_time_ms?: number
    memory_peak_kb?: number
    exit_code?: number
  }
  observed_at: string
}

export interface GateArtifactRecord {
  id: string
  status: 'approved' | 'rejected' | 'pending'
  claim: ArtifactClaim
  observation?: ArtifactObservation
  gate_reason?: string
}

export interface ValidationGateDashboardProps {
  currentNode?: GateNodeState
  artifacts?: GateArtifactRecord[]
  onRerunValidation?: (artifactId: string) => void
  isLoading?: boolean
}

export const DEFAULT_PIPELINE_NODES: { id: GateNodeState; labelKey: string; defaultLabel: string }[] = [
  { id: 'generating', labelKey: 'validationGate.nodes.generating', defaultLabel: 'Code Generation' },
  { id: 'ast_validation', labelKey: 'validationGate.nodes.astValidation', defaultLabel: 'AST Validation' },
  { id: 'sandbox_execution', labelKey: 'validationGate.nodes.sandboxExecution', defaultLabel: 'Sandbox Execution' },
  { id: 'validation_gate', labelKey: 'validationGate.nodes.validationGate', defaultLabel: 'Validation Gate' },
]

const PIPELINE_ORDER: GateNodeState[] = ['generating', 'ast_validation', 'sandbox_execution', 'validation_gate']

export function ValidationGateDashboard({
  currentNode = 'validation_gate',
  artifacts = [],
  onRerunValidation,
  isLoading = false,
}: ValidationGateDashboardProps) {
  const { t } = useTranslation()
  const [filter, setFilter] = useState<'all' | 'approved' | 'rejected' | 'pending'>('all')
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(
    artifacts.length > 0 ? artifacts[0].id : null
  )

  const filteredArtifacts = useMemo(() => {
    if (filter === 'all') return artifacts
    return artifacts.filter((a) => a.status === filter)
  }, [artifacts, filter])

  const selectedArtifact = useMemo(() => {
    const found = artifacts.find((a) => a.id === selectedArtifactId)
    return found || filteredArtifacts[0] || artifacts[0] || null
  }, [artifacts, filteredArtifacts, selectedArtifactId])

  const approvedCount = artifacts.filter((a) => a.status === 'approved').length
  const rejectedCount = artifacts.filter((a) => a.status === 'rejected').length
  const pendingCount = artifacts.filter((a) => a.status === 'pending').length

  const getNodeStatus = (nodeId: GateNodeState): 'completed' | 'current' | 'pending' | 'failed' => {
    if (currentNode === 'rejected' && nodeId === 'validation_gate') {
      return 'failed'
    }
    if (currentNode === 'approved') {
      return 'completed'
    }
    const currentIndex = PIPELINE_ORDER.indexOf(currentNode)
    const nodeIndex = PIPELINE_ORDER.indexOf(nodeId)

    if (currentIndex === -1) return 'pending'
    if (nodeIndex < currentIndex) return 'completed'
    if (nodeIndex === currentIndex) return 'current'
    return 'pending'
  }

  if (isLoading) {
    return (
      <div data-testid="validation-gate-loading" className="rounded-xl border border-surface-700 bg-surface-900/60 p-8 text-center">
        <RefreshCw className="mx-auto mb-3 h-8 w-8 animate-spin text-brand-400" />
        <p className="text-sm text-gray-400">
          {t('validationGate.loading', { defaultValue: 'Evaluating LangGraph validation gate execution states...' })}
        </p>
      </div>
    )
  }

  return (
    <div data-testid="validation-gate-dashboard" className="space-y-6">
      {/* Header & Metric Strip */}
      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <Shield className="h-6 w-6 text-brand-400" />
            <h2 className="text-lg font-bold text-white">
              {t('validationGate.title', { defaultValue: 'LangGraph Validation Gate & Verification' })}
            </h2>
          </div>
          <p className="mt-1 text-xs text-gray-400">
            {t('validationGate.subtitle', {
              defaultValue: 'Sandboxed code execution, AST syntax validation, and audit evidence telemetry',
            })}
          </p>
        </div>

        {/* Counter Summary */}
        <div className="flex items-center gap-2 text-xs">
          <span className="flex items-center gap-1 rounded-md border border-emerald-500/20 bg-emerald-500/10 px-2.5 py-1 font-semibold text-emerald-400">
            <CheckCircle2 size={13} />
            {approvedCount} {t('validationGate.counts.approved', { defaultValue: 'Approved' })}
          </span>
          <span className="flex items-center gap-1 rounded-md border border-rose-500/20 bg-rose-500/10 px-2.5 py-1 font-semibold text-rose-400">
            <XCircle size={13} />
            {rejectedCount} {t('validationGate.counts.rejected', { defaultValue: 'Rejected' })}
          </span>
          {pendingCount > 0 && (
            <span className="flex items-center gap-1 rounded-md border border-amber-500/20 bg-amber-500/10 px-2.5 py-1 font-semibold text-amber-400">
              <Clock size={13} />
              {pendingCount} {t('validationGate.counts.pending', { defaultValue: 'Pending' })}
            </span>
          )}
        </div>
      </div>

      {/* Execution Stepper / State Transitions */}
      <div
        data-testid="pipeline-stepper"
        className="rounded-xl border border-surface-700 bg-surface-900/70 p-4 shadow-sm"
      >
        <div className="mb-3 flex items-center justify-between text-xs text-gray-400">
          <span className="font-semibold uppercase tracking-wider text-gray-400">
            {t('validationGate.workflowState', { defaultValue: 'LangGraph Pipeline State' })}
          </span>
          <span className="font-mono text-brand-400">node: {currentNode}</span>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-4">
          {DEFAULT_PIPELINE_NODES.map((node, index) => {
            const status = getNodeStatus(node.id)
            return (
              <div
                key={node.id}
                data-testid={`pipeline-node-${node.id}`}
                className={`relative flex items-center gap-3 rounded-lg border p-3 transition-colors ${
                  status === 'current'
                    ? 'border-brand-500/50 bg-brand-500/10 text-brand-300 ring-1 ring-brand-500/40'
                    : status === 'completed'
                    ? 'border-emerald-500/30 bg-emerald-500/5 text-emerald-300'
                    : status === 'failed'
                    ? 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                    : 'border-surface-700 bg-surface-800/40 text-gray-400'
                }`}
              >
                <div className="shrink-0">
                  {status === 'completed' && <CheckCircle2 className="h-5 w-5 text-emerald-400" />}
                  {status === 'current' && <RefreshCw className="h-5 w-5 animate-spin text-brand-400" />}
                  {status === 'failed' && <ShieldAlert className="h-5 w-5 text-rose-400" />}
                  {status === 'pending' && <Clock className="h-5 w-5 text-gray-500" />}
                </div>

                <div className="min-w-0 flex-1">
                  <p className="text-[10px] uppercase tracking-wide text-gray-500">Step {index + 1}</p>
                  <p className="truncate text-xs font-semibold">
                    {t(node.labelKey, { defaultValue: node.defaultLabel })}
                  </p>
                </div>

                {index < DEFAULT_PIPELINE_NODES.length - 1 && (
                  <ArrowRight className="hidden text-gray-600 md:block" size={14} />
                )}
              </div>
            )
          })}
        </div>
      </div>

      {/* Filter Tabs */}
      <div className="flex items-center justify-between border-b border-surface-700 pb-3">
        <div className="flex items-center gap-1">
          <Filter size={14} className="mr-2 text-gray-400" />
          {(['all', 'approved', 'rejected', 'pending'] as const).map((key) => (
            <button
              key={key}
              data-testid={`filter-${key}`}
              onClick={() => setFilter(key)}
              className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                filter === key
                  ? 'bg-brand-500/20 text-brand-300 border border-brand-500/30'
                  : 'text-gray-400 hover:bg-surface-800 hover:text-white'
              }`}
            >
              {t(`validationGate.filters.${key}`, {
                defaultValue: key.charAt(0).toUpperCase() + key.slice(1),
              })}
              {key === 'all' && ` (${artifacts.length})`}
              {key === 'approved' && ` (${approvedCount})`}
              {key === 'rejected' && ` (${rejectedCount})`}
              {key === 'pending' && ` (${pendingCount})`}
            </button>
          ))}
        </div>
      </div>

      {/* Artifact Verification Workspace */}
      {artifacts.length === 0 ? (
        <div className="rounded-xl border border-surface-700 bg-surface-900/40 p-8 text-center text-sm text-gray-400">
          <FileCode className="mx-auto mb-2 h-8 w-8 text-gray-500" />
          <p>{t('validationGate.noArtifacts', { defaultValue: 'No artifacts recorded in the current LangGraph state.' })}</p>
        </div>
      ) : filteredArtifacts.length === 0 ? (
        <div className="rounded-xl border border-surface-700 bg-surface-900/40 p-8 text-center text-sm text-gray-400">
          <AlertTriangle className="mx-auto mb-2 h-8 w-8 text-amber-400" />
          <p>
            {t('validationGate.noFilteredArtifacts', {
              defaultValue: 'No artifacts matching the selected filter.',
            })}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* Artifacts List (Left) */}
          <div className="space-y-3 lg:col-span-5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-400">
              {t('validationGate.artifactsList', { defaultValue: 'Evaluated Artifacts' })}
            </h3>
            <div className="space-y-2">
              {filteredArtifacts.map((artifact) => {
                const isSelected = selectedArtifact?.id === artifact.id
                return (
                  <div
                    key={artifact.id}
                    data-testid={`artifact-card-${artifact.id}`}
                    onClick={() => setSelectedArtifactId(artifact.id)}
                    className={`cursor-pointer rounded-lg border p-3 transition-all ${
                      isSelected
                        ? 'border-brand-500/50 bg-brand-950/30 ring-1 ring-brand-500/30'
                        : 'border-surface-700 bg-surface-900/70 hover:border-surface-600'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <Code2 size={14} className="shrink-0 text-brand-400" />
                          <p className="truncate font-mono text-xs font-semibold text-gray-200">
                            {artifact.claim.target_file}
                          </p>
                        </div>
                        <p className="mt-1 line-clamp-1 text-[11px] text-gray-400">
                          {artifact.claim.claimed_intent}
                        </p>
                      </div>

                      <div className="shrink-0">
                        {artifact.status === 'approved' && (
                          <span className="inline-flex items-center gap-1 rounded bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-400 border border-emerald-500/20">
                            <CheckCircle2 size={11} />
                            Approved
                          </span>
                        )}
                        {artifact.status === 'rejected' && (
                          <span className="inline-flex items-center gap-1 rounded bg-rose-500/10 px-2 py-0.5 text-[10px] font-semibold text-rose-400 border border-rose-500/20">
                            <XCircle size={11} />
                            Rejected
                          </span>
                        )}
                        {artifact.status === 'pending' && (
                          <span className="inline-flex items-center gap-1 rounded bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-400 border border-amber-500/20">
                            <Clock size={11} />
                            Pending
                          </span>
                        )}
                      </div>
                    </div>

                    {artifact.observation?.security_flags && artifact.observation.security_flags.length > 0 && (
                      <div className="mt-2 flex items-center gap-1 text-[11px] text-rose-400">
                        <ShieldAlert size={12} />
                        <span>{artifact.observation.security_flags.length} security alert(s)</span>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </div>

          {/* Detailed Dual-Pane Inspector (Claim vs Observation - STD-AUD-1) */}
          <div className="lg:col-span-7">
            {selectedArtifact ? (
              <div
                data-testid="artifact-detail"
                className="space-y-4 rounded-xl border border-surface-700 bg-surface-900/80 p-5"
              >
                {/* Header */}
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between border-b border-surface-700 pb-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-bold text-white">
                        {selectedArtifact.claim.target_file}
                      </span>
                      <span className="rounded bg-surface-800 px-2 py-0.5 font-mono text-[10px] text-gray-400">
                        {selectedArtifact.claim.language}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-gray-400">
                      ID: <span className="font-mono">{selectedArtifact.id}</span>
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    {onRerunValidation && (
                      <button
                        data-testid={`rerun-btn-${selectedArtifact.id}`}
                        onClick={() => onRerunValidation(selectedArtifact.id)}
                        className="inline-flex items-center gap-1 rounded-md border border-surface-600 bg-surface-800 px-2.5 py-1 text-xs font-medium text-gray-200 hover:bg-surface-700 hover:text-white"
                      >
                        <RefreshCw size={12} />
                        {t('validationGate.rerun', { defaultValue: 'Re-run Validation' })}
                      </button>
                    )}
                    {selectedArtifact.status === 'approved' ? (
                      <span className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-semibold text-emerald-400">
                        <ShieldCheck size={14} />
                        {t('validationGate.status.approved', { defaultValue: 'Gate Approved' })}
                      </span>
                    ) : selectedArtifact.status === 'rejected' ? (
                      <span className="inline-flex items-center gap-1 rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-xs font-semibold text-rose-400">
                        <ShieldAlert size={14} />
                        {t('validationGate.status.rejected', { defaultValue: 'Gate Rejected' })}
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-xs font-semibold text-amber-400">
                        <Clock size={14} />
                        {t('validationGate.status.pending', { defaultValue: 'Pending Evaluation' })}
                      </span>
                    )}
                  </div>
                </div>

                {/* Gate Reason Banner */}
                {selectedArtifact.gate_reason && (
                  <div
                    className={`rounded-lg border p-3 text-xs ${
                      selectedArtifact.status === 'rejected'
                        ? 'border-rose-500/30 bg-rose-950/20 text-rose-300'
                        : 'border-emerald-500/30 bg-emerald-950/20 text-emerald-300'
                    }`}
                  >
                    <p className="font-semibold uppercase tracking-wider text-[10px]">
                      {t('validationGate.reasonLabel', { defaultValue: 'Gate Decision Reason' })}:
                    </p>
                    <p className="mt-0.5">{selectedArtifact.gate_reason}</p>
                  </div>
                )}

                {/* STD-AUD-1 Compliance: Separation of Claim and Observation */}
                <div className="grid grid-cols-1 gap-4">
                  {/* Pane 1: Agent Claim */}
                  <div
                    data-testid="claim-pane"
                    className="rounded-lg border border-amber-500/20 bg-amber-950/10 p-3.5 space-y-2.5"
                  >
                    <div className="flex items-center justify-between border-b border-amber-500/20 pb-2">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-400">
                        <Code2 size={14} />
                        <span>{t('validationGate.claim.title', { defaultValue: 'Agent Claim (Unverified Payload)' })}</span>
                      </div>
                      <span className="text-[10px] text-amber-400/70 font-mono">STD-AUD-1 Claim</span>
                    </div>

                    <div>
                      <p className="text-[11px] font-medium text-gray-400">
                        {t('validationGate.claim.intent', { defaultValue: 'Claimed Intent' })}:
                      </p>
                      <p className="text-xs text-gray-200 mt-0.5">{selectedArtifact.claim.claimed_intent}</p>
                    </div>

                    {selectedArtifact.claim.dependencies && selectedArtifact.claim.dependencies.length > 0 && (
                      <div>
                        <p className="text-[11px] font-medium text-gray-400">
                          {t('validationGate.claim.dependencies', { defaultValue: 'Claimed Dependencies' })}:
                        </p>
                        <div className="flex flex-wrap gap-1 mt-1">
                          {selectedArtifact.claim.dependencies.map((dep, idx) => (
                            <span
                              key={idx}
                              className="rounded bg-surface-800 border border-surface-700 px-1.5 py-0.5 font-mono text-[10px] text-amber-300"
                            >
                              {dep}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}

                    <div>
                      <p className="text-[11px] font-medium text-gray-400 mb-1">
                        {t('validationGate.claim.code', { defaultValue: 'Generated Code Content' })}:
                      </p>
                      <pre className="max-h-48 overflow-x-auto rounded bg-surface-950 p-2.5 font-mono text-[11px] text-gray-300 border border-surface-800">
                        <code>{selectedArtifact.claim.code_content}</code>
                      </pre>
                    </div>
                  </div>

                  {/* Pane 2: System Observation (Evidence) */}
                  <div
                    data-testid="observation-pane"
                    className="rounded-lg border border-sky-500/20 bg-sky-950/10 p-3.5 space-y-2.5"
                  >
                    <div className="flex items-center justify-between border-b border-sky-500/20 pb-2">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-sky-400">
                        <Terminal size={14} />
                        <span>{t('validationGate.observation.title', { defaultValue: 'System Observation (Verified Evidence)' })}</span>
                      </div>
                      <span className="text-[10px] text-sky-400/70 font-mono">STD-AUD-1 Observation</span>
                    </div>

                    {selectedArtifact.observation ? (
                      <>
                        <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                          <div className="rounded bg-surface-900/60 p-2 border border-surface-800">
                            <p className="text-[10px] text-gray-500">AST Valid</p>
                            <p
                              className={`font-semibold ${
                                selectedArtifact.observation.is_valid ? 'text-emerald-400' : 'text-rose-400'
                              }`}
                            >
                              {selectedArtifact.observation.is_valid ? 'Passed' : 'Failed'}
                            </p>
                          </div>
                          <div className="rounded bg-surface-900/60 p-2 border border-surface-800">
                            <p className="text-[10px] text-gray-500">Exec Time</p>
                            <p className="font-semibold text-gray-200">
                              {selectedArtifact.observation.metrics?.execution_time_ms != null
                                ? `${selectedArtifact.observation.metrics.execution_time_ms} ms`
                                : 'N/A'}
                            </p>
                          </div>
                          <div className="rounded bg-surface-900/60 p-2 border border-surface-800">
                            <p className="text-[10px] text-gray-500">Memory Peak</p>
                            <p className="font-semibold text-gray-200">
                              {selectedArtifact.observation.metrics?.memory_peak_kb != null
                                ? `${selectedArtifact.observation.metrics.memory_peak_kb} KB`
                                : 'N/A'}
                            </p>
                          </div>
                          <div className="rounded bg-surface-900/60 p-2 border border-surface-800">
                            <p className="text-[10px] text-gray-500">Exit Code</p>
                            <p
                              className={`font-semibold ${
                                selectedArtifact.observation.metrics?.exit_code === 0
                                  ? 'text-emerald-400'
                                  : 'text-rose-400'
                              }`}
                            >
                              {selectedArtifact.observation.metrics?.exit_code != null
                                ? selectedArtifact.observation.metrics.exit_code
                                : 'N/A'}
                            </p>
                          </div>
                        </div>

                        {/* Security Flags */}
                        {selectedArtifact.observation.security_flags.length > 0 && (
                          <div>
                            <p className="text-[11px] font-semibold text-rose-400 flex items-center gap-1">
                              <ShieldAlert size={12} />
                              Security Flags Observed:
                            </p>
                            <ul className="mt-1 list-inside list-disc text-xs text-rose-300 space-y-0.5">
                              {selectedArtifact.observation.security_flags.map((flag, idx) => (
                                <li key={idx} className="font-mono text-[11px]">
                                  {flag}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}

                        {/* Errors */}
                        {selectedArtifact.observation.errors.length > 0 && (
                          <div>
                            <p className="text-[11px] font-semibold text-rose-400 flex items-center gap-1">
                              <Bug size={12} />
                              Validation Errors:
                            </p>
                            <ul className="mt-1 list-inside list-disc text-xs text-rose-300 space-y-0.5">
                              {selectedArtifact.observation.errors.map((err, idx) => (
                                <li key={idx} className="font-mono text-[11px]">
                                  {err}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}

                        {/* Sandbox Execution Logs */}
                        {selectedArtifact.observation.execution_logs && (
                          <div>
                            <p className="text-[11px] font-medium text-gray-400 mb-1">
                              Sandbox Console Logs:
                            </p>
                            <pre className="max-h-36 overflow-x-auto rounded bg-surface-950 p-2.5 font-mono text-[11px] text-gray-300 border border-surface-800">
                              <code>{selectedArtifact.observation.execution_logs}</code>
                            </pre>
                          </div>
                        )}

                        <p className="text-[10px] text-gray-500">
                          Observed at: {new Date(selectedArtifact.observation.observed_at).toLocaleString()}
                        </p>
                      </>
                    ) : (
                      <p className="text-xs text-gray-400 italic">
                        {t('validationGate.observation.noEvidence', {
                          defaultValue: 'No observation recorded yet for this artifact.',
                        })}
                      </p>
                    )}
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      )}
    </div>
  )
}
