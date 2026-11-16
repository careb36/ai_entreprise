# ADR 0001: Sandboxed LangGraph Validation Node for AI Artifacts

## Context
La Fabrique utilizes LangGraph to orchestrate AI agents that generate code artifacts. Executing untrusted, AI-generated code directly within our primary FastAPI backend or orchestrator process introduces severe security vulnerabilities (e.g., remote code execution, resource exhaustion) and stability risks. We must securely evaluate and validate these artifacts before the state orchestration progresses to deployment or integration phases.

## Decision
We will implement a dedicated, isolated LangGraph node responsible exclusively for artifact validation. 
- The Validation Node will delegate code execution to an ephemeral, network-isolated sandbox (e.g., Docker or gVisor-backed environment).
- Following **STD-AUD-1**, the system will strictly separate the AI agent's **claims** (the generated code, intended behavior) from the sandbox daemon's **observations** (exit code, stdout, stderr, execution time, security violations).
- The LangGraph state will only progress to the next stage if the validation observation meets strict acceptance criteria (e.g., `exit_code == 0` and no security violations). If validation fails, the state routes back to the agent for correction.
- The node will persist both the claim and the observation to the PostgreSQL relational audit layer for compliance and lineage tracking.

## Consequences
- **Security:** Complete isolation protects the host system, Neo4j graph stores, and PostgreSQL layers from malicious payloads.
- **Latency:** Provisioning ephemeral sandboxes introduces execution latency to the LangGraph loop.
- **Infrastructure:** Requires the operational maintenance of a secure sandbox execution service.
- **Architecture:** Enforces loose coupling by injecting the sandbox client and audit client into the node via explicit interfaces (**STD-ARCH-2**).
