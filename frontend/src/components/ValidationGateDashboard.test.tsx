import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import {
  ValidationGateDashboard,
  type GateArtifactRecord,
} from './ValidationGateDashboard'

// Mock react-i18next so t() returns defaultValue or key
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_key: string, options?: { defaultValue?: string }) => options?.defaultValue ?? _key,
  }),
}))

describe('ValidationGateDashboard', () => {
  const mockApprovedArtifact: GateArtifactRecord = {
    id: 'art-001',
    status: 'approved',
    gate_reason: 'AST security check clean, sandbox executed with exit code 0',
    claim: {
      artifact_id: 'art-001',
      target_file: 'src/utils/math.py',
      language: 'python',
      claimed_intent: 'Add factorial and fibonacci calculation functions',
      code_content: 'def factorial(n: int) -> int:\n    return 1 if n <= 1 else n * factorial(n - 1)',
      dependencies: ['typing'],
    },
    observation: {
      artifact_id: 'art-001',
      is_valid: true,
      security_flags: [],
      errors: [],
      execution_logs: 'Running test_factorial...\nOK (all tests passed)',
      metrics: {
        execution_time_ms: 45,
        memory_peak_kb: 1024,
        exit_code: 0,
      },
      observed_at: '2026-11-08T20:00:00Z',
    },
  }

  const mockRejectedArtifact: GateArtifactRecord = {
    id: 'art-002',
    status: 'rejected',
    gate_reason: 'Security violation: forbidden system command execution detected by AST validator',
    claim: {
      artifact_id: 'art-002',
      target_file: 'src/utils/exec.py',
      language: 'python',
      claimed_intent: 'Execute system maintenance shell commands',
      code_content: 'import os\nos.system("rm -rf /tmp/cache")',
      dependencies: ['os'],
    },
    observation: {
      artifact_id: 'art-002',
      is_valid: false,
      security_flags: ['DangerousImport: os', 'ForbiddenCall: os.system'],
      errors: ['Security AST policy violated: execution of arbitrary system calls forbidden.'],
      execution_logs: 'Sandbox pre-execution check: AST rejected before runtime execution.',
      metrics: {
        execution_time_ms: 12,
        memory_peak_kb: 512,
        exit_code: 1,
      },
      observed_at: '2026-11-08T20:05:00Z',
    },
  }

  const mockArtifacts: GateArtifactRecord[] = [mockApprovedArtifact, mockRejectedArtifact]

  it('renders dashboard with pipeline states and artifact counts', () => {
    render(
      <ValidationGateDashboard
        currentNode="validation_gate"
        artifacts={mockArtifacts}
      />
    )

    expect(screen.getByTestId('validation-gate-dashboard')).toBeInTheDocument()
    expect(screen.getByTestId('pipeline-stepper')).toBeInTheDocument()
    expect(screen.getByText(/1 Approved/i)).toBeInTheDocument()
    expect(screen.getByText(/1 Rejected/i)).toBeInTheDocument()
  })

  it('renders all LangGraph pipeline nodes and highlights current node', () => {
    render(
      <ValidationGateDashboard
        currentNode="ast_validation"
        artifacts={mockArtifacts}
      />
    )

    const astNode = screen.getByTestId('pipeline-node-ast_validation')
    expect(astNode).toBeInTheDocument()
    expect(screen.getByTestId('pipeline-node-generating')).toBeInTheDocument()
    expect(screen.getByTestId('pipeline-node-sandbox_execution')).toBeInTheDocument()
    expect(screen.getByTestId('pipeline-node-validation_gate')).toBeInTheDocument()
  })

  it('filters artifacts by status when filter buttons are clicked', () => {
    render(
      <ValidationGateDashboard
        currentNode="validation_gate"
        artifacts={mockArtifacts}
      />
    )

    // Initially both are present
    expect(screen.getByTestId('artifact-card-art-001')).toBeInTheDocument()
    expect(screen.getByTestId('artifact-card-art-002')).toBeInTheDocument()

    // Filter approved only
    fireEvent.click(screen.getByTestId('filter-approved'))
    expect(screen.getByTestId('artifact-card-art-001')).toBeInTheDocument()
    expect(screen.queryByTestId('artifact-card-art-002')).not.toBeInTheDocument()

    // Filter rejected only
    fireEvent.click(screen.getByTestId('filter-rejected'))
    expect(screen.queryByTestId('artifact-card-art-001')).not.toBeInTheDocument()
    expect(screen.getByTestId('artifact-card-art-002')).toBeInTheDocument()

    // Filter all
    fireEvent.click(screen.getByTestId('filter-all'))
    expect(screen.getByTestId('artifact-card-art-001')).toBeInTheDocument()
    expect(screen.getByTestId('artifact-card-art-002')).toBeInTheDocument()
  })

  it('enforces STD-AUD-1 by rendering claims and observations in distinct panes', () => {
    render(
      <ValidationGateDashboard
        currentNode="validation_gate"
        artifacts={mockArtifacts}
      />
    )

    // Select the rejected artifact to inspect violations
    fireEvent.click(screen.getByTestId('artifact-card-art-002'))

    const claimPane = screen.getByTestId('claim-pane')
    const observationPane = screen.getByTestId('observation-pane')

    expect(claimPane).toBeInTheDocument()
    expect(observationPane).toBeInTheDocument()

    // Claim contains what the agent submitted
    expect(claimPane).toHaveTextContent('Execute system maintenance shell commands')
    expect(claimPane).toHaveTextContent('os.system("rm -rf /tmp/cache")')

    // Observation contains what the validation system observed
    expect(observationPane).toHaveTextContent('ForbiddenCall: os.system')
    expect(observationPane).toHaveTextContent('Security AST policy violated')
  })

  it('triggers onRerunValidation when re-run button is clicked', () => {
    const handleRerun = vi.fn()
    render(
      <ValidationGateDashboard
        currentNode="validation_gate"
        artifacts={mockArtifacts}
        onRerunValidation={handleRerun}
      />
    )

    const rerunBtn = screen.getByTestId('rerun-btn-art-001')
    fireEvent.click(rerunBtn)

    expect(handleRerun).toHaveBeenCalledTimes(1)
    expect(handleRerun).toHaveBeenCalledWith('art-001')
  })

  it('renders loading state when isLoading is true', () => {
    render(<ValidationGateDashboard isLoading={true} />)
    expect(screen.getByTestId('validation-gate-loading')).toBeInTheDocument()
  })
})
