# 10. Threats: what the design changes at the trust boundaries

Part of the [target architecture](README.md). STRIDE over the boundaries the
design adds or moves (Microsoft SDL practice 3; the `threat-model` skill's
boundaries). Each changed component gets its own threat model before it is
built; this is the overview.

## Boundaries touched

1. **Agent ↔ work sandbox** (new: a shell inside a long-lived container).
2. **Daemon ↔ backend** (new subjects: `workspace.sandbox.*`,
   `workspace.verify.run`).
3. **Check sandbox ↔ verdict** (the observation that decides done).
4. **Proxy ↔ backend** (new: the `model_calls` ledger).
5. **Knowledge store ↔ prompts** (agent-written text that later agents read).
6. **Anchors** (now over every chain head).

## STRIDE

| Boundary | Threat | Mitigation |
|---|---|---|
| 1 | **Elevation**: the agent escapes the container | no capabilities, `no-new-privileges`, non-root user mapped to the worktree's owner, no Docker socket, pids/CPU/memory limits; container is the default, host needs an acknowledgement ([02](02-sandbox.md)) |
| 1 | **Information disclosure**: the agent reads secrets | only named variables reach the sandbox; values from the daemon's env; no network by default; the daemon's deny list |
| 1 | **Denial of service**: a fork bomb, a runaway process | pid limit, timeouts per command, idle stop, concurrency cap |
| 1 | **Tampering** with things outside the worktree | only the worktree is mounted; `/tmp` is a tmpfs |
| 2 | **Spoofing**: a process other than the daemon answers | NATS per-component users and TLS (exists, `SECURITY.md`, "Securing the bus"); replies checked for the requested commit |
| 2 | **Tampering**: a reply claims a different tree | the reply names `tree_sha`; the backend compares it with the commit the delivery reported and the Verifier refuses a mismatch |
| 3 | **Tampering**: the agent makes its tests pass by editing them | acceptance tests hashed and restored (exists, `delivery_checks.guard_test_files`), `acceptance_tests_untouched` refutes; the check sandbox starts from the committed tree, so state the agent left in its work sandbox does not count |
| 3 | **Repudiation**: "the tests passed" without proof | the verification row holds the command, exit code, duration, image digest, tree sha and the full log's object id; the row is chained and anchored |
| 3 | **Tampering**: the agent weakens the test command | the command comes from the task's checks and the stack profile, validated at planning; the agent's `run_checks` is a claim; the platform runs its own |
| 4 | **Tampering**: the proxy's ledger forged by the producer | the producer never writes it; the proxy computes request/response hashes and the backend accepts ledger rows only from the proxy's identity |
| 4 | **Information disclosure**: prompts stored | the ledger stores hashes, token counts and model names, not contents |
| 5 | **Tampering / prompt injection**: an agent writes knowledge that steers later agents | items are `proposed` until a task is accepted or a person approves; sources must resolve; retrieval marks the text as data; a person can retire items |
| 6 | **Repudiation**: a chain rewritten with the signing key | every head under an externally anchored Merkle root (RFC 3161 or customer key) |
| all | **Elevation**: a removed module's endpoints left reachable | optional modules register no route when off (`test_optional_modules.py`) |

## What this design removes from the attack surface

- Neo4j (a database with its own credentials and an enterprise image).
- The LangChain stack and the persona graph's unconsumed NATS publish.
- `prune_glassroom`, a latent way to break the evidence chains.
- The host sandbox as a default.
