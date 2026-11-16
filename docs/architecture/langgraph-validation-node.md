# LangGraph Validation Node Architecture

## Overview
The Validation Node acts as a secure, sandboxed gateway within the LangGraph orchestration loop. It evaluates AI-generated code artifacts before state progression, ensuring that malicious or malformed code cannot affect the host system or downstream services.

## Sequence Diagram

```mermaid
sequenceDiagram
    participant Agent as LangGraph Agent Node
    participant State as LangGraph State
    participant ValNode as Validation Node
    participant Sandbox as Sandbox Daemon
    participant Audit as PostgreSQL Audit Layer

    Agent->>State: Update State (AgentClaim: code, language)
    State->>ValNode: Trigger Validation (AgentClaim)
    
    activate ValNode
    ValNode->>Sandbox: Execute (code, language, limits)
    
    activate Sandbox
    Note over Sandbox: Runs in ephemeral, network-isolated container
    Sandbox-->>ValNode: Return ExecutionObservation (exit_code, stdout, stderr, metrics)
    deactivate Sandbox

    ValNode->>ValNode: Evaluate Observation (exit_code == 0, no violations)
    
    ValNode->>Audit: Persist Audit Record (Claim + Observation)
    
    ValNode->>State: Update State (ExecutionObservation, is_valid)
    deactivate ValNode

    alt is_valid == true
        State->>NextNode: Progress to Deployment/Integration
    else is_valid == false
        State->>Agent: Return to Agent for Correction (Feedback Loop)
    end
