# ADR 0002: LangGraph Sandboxed Validation Node

## Context
During the autonomous execution loop, AI-generated code must be evaluated and validated before the state can progress to deployment or further integration. Executing untrusted code poses significant security and stability risks to the host environment. We need a secure, isolated mechanism to validate code artifacts within our LangGraph orchestration workflow.

## Decision
We will introduce a `validate_artifact_node` into our LangGraph state machine. This node will:
1. Read the proposed code from the graph state (`validation_input`).
2. Delegate the actual execution to a `SandboxExecutor` interface. The implementation of this interface will run the code in a sandboxed environment (e.g., isolated container, gVisor, or WebAssembly) to prevent unauthorized system access.
3. Capture standard output, standard error, and security flags.
4. Update the graph state with a `validation_output` object that explicitly separates claims (what the code attempted) from observations (execution logs, security flags).

### Sequence Diagram
```mermaid
sequenceDiagram
    participant LangGraph as LangGraph Orchestrator
    participant Node as Validation Node
    participant Sandbox as SandboxExecutor
    
    LangGraph->>Node: Invoke with state (validation_input)
    Node->>Sandbox: execute(code, language, timeout)
    activate Sandbox
    Sandbox-->>Node: Return result (success, stdout, stderr, security_flags)
    deactivate Sandbox
    
    alt is_valid == true
        Node-->>LangGraph: Return state update (validation_output: valid)
    else is_valid == false
        Node-->>LangGraph: Return state update (validation_output: invalid, errors)
    end
