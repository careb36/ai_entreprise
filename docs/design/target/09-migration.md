# 09. Migration: the order of work

Part of the [target architecture](README.md). Each numbered step is one
pull request, landed with `scripts/land.sh`, with its tests and its
changelog fragment. A phase ends with a real sprint on the factory's own
company, measured with the metrics of [07](07-learning.md); the next phase
starts only when its exit criterion holds.

## Phase 0: no silent "verified" (before sprint 3 resumes)

| # | Step | Docs |
|---|---|---|
| 0.1 | Land `fix/qa-reviews-task-branch` (the reviewer reads the branch diff) | [05](05-acceptance.md) |
| 0.2 | Required checks: a missing `tests_run` is `unverifiable` with the reason; the delivery records why tests did not run; always-pass checks move to `evidence.context`; `Verification.required`, `policy_version`; v0 rows labelled | [01](01-verification.md) |
| 0.3 | Acknowledgements table; `start_sprint` refuses with tests off or host sandbox and no acknowledgement; `/health` degraded with the reason and HTTP status by severity | [01](01-verification.md), [02](02-sandbox.md) |
| 0.4 | Stack image builder in the daemon (generated Dockerfile from the stack profile, cached by digest); `DELIVERY_SANDBOX=container` default; image digest and duration on every run | [02](02-sandbox.md) |
| 0.5 | Tests on for the factory's company with the built image; the agent's `run_tests` offered | [02](02-sandbox.md), [04](04-agent-runtime.md) |
| 0.6 | The reviewer sees the Verifier's checks and test output; one rework budget (`MAX_REWORKS`); rework instructions ask for edits, not whole files | [05](05-acceptance.md) |
| 0.7 | Remove `prune_glassroom`; retention test over chained tables | [06](06-evidence-store.md) |

**Exit**: sprint 3 resumed; every code task's verification has a
`tests_run` result from the platform; no `verified` without it.

## Phase 1: tasks a machine can check

| # | Step | Docs |
|---|---|---|
| 1.1 | Task contract columns (`checks`, `capabilities`, `profile`, widened `kind`); legacy defaults | [03](03-planning.md) |
| 1.2 | `plan_check` in report mode; PO prompt with the contract, stack commands and existing tests | [03](03-planning.md) |
| 1.3 | `plan_check` enforcing; one repair call; no silent refit | [03](03-planning.md) |
| 1.4 | Required checks read from the task's checks | [01](01-verification.md) |

**Exit**: a sprint planned with the contract; 0 tasks without a machine
check; 0 assignees without the capabilities.

## Phase 2: one agent with a computer

| # | Step | Docs |
|---|---|---|
| 2.1 | Token and wall-clock budget; no tool-less forced answer; read window 400 lines | [04](04-agent-runtime.md) |
| 2.2 | Work sandbox (`workspace.sandbox.start/exec/stop`); `shell` and `run_checks` tools | [02](02-sandbox.md), [04](04-agent-runtime.md) |
| 2.3 | `workspace.verify.run`: verification in a fresh check sandbox from the committed tree | [01](01-verification.md), [02](02-sandbox.md) |
| 2.4 | History condensation | [04](04-agent-runtime.md) |
| 2.5 | `run_events` with chaining; `run_id` on model turns; `model_calls` ledger from the proxy | [04](04-agent-runtime.md), [06](06-evidence-store.md) |
| 2.6 | Profiles as data; the Architect as a tool | [04](04-agent-runtime.md) |
| 2.7 | Anchors cover every chain head | [06](06-evidence-store.md) |

**Exit**: first-attempt verified rate measured and above Phase 1's.

## Phase 3: acceptance by evidence

| # | Step | Docs |
|---|---|---|
| 3.1 | Transition table; every status change through it | [05](05-acceptance.md) |
| 3.2 | Decision table replaces the `APPROVED:` path; structured reviewer with read tools; `accepted_unverified` | [05](05-acceptance.md) |

**Exit**: no task reaches done from a model's output alone (invariant test
green); history check clean.

## Phase 4: remove and simplify

| # | Step | Docs |
|---|---|---|
| 4.1 | Persona graph, kickoff publish, OpenProject, `/v1/generate`, Generate page | [08](08-platform.md) |
| 4.2 | LangChain stack; one LLM client | [08](08-platform.md) |
| 4.3 | Dead modules, `performance_metrics`, unused dependencies | [08](08-platform.md) |
| 4.4 | Lineage queries and `/v1/lineage`; the Lineage page on them | [06](06-evidence-store.md) |
| 4.5 | Neo4j and Engram removed (export script first) | [06](06-evidence-store.md) |
| 4.6 | Janitor jobs into the backend; Jaeger behind a profile; OTel in the backend; NATS subjects cleaned; config doc check | [08](08-platform.md) |
| 4.7 | Optional modules behind flags | [08](08-platform.md) |

**Exit**: five always-on containers; `check_architecture` denies the
removed imports; the suite green.

## Phase 5: learning

| # | Step | Docs |
|---|---|---|
| 5.1 | `knowledge_items` with unpadded embeddings; migrate wiki and memory | [07](07-learning.md) |
| 5.2 | Learning at done: promote proposed items, gotchas from fixes | [07](07-learning.md) |
| 5.3 | Candidate loop per task window (procedures, prompts, budgets) | [07](07-learning.md) |
| 5.4 | Measured routing | [07](07-learning.md) |

**Exit**: a sprint whose later tasks retrieve knowledge the earlier ones
produced; a candidate evaluated and kept or reverted on measured metrics.

## Rollback

Each step is behind the data it adds, not a flag that forks the code: a
column with a default, a new table, a new subject the old daemon does not
announce (the backend falls back to the current path when the daemon's
protocol version lacks it, as `daemon_liveness` already allows). Removals
(Phase 4) come only after their replacements have run one sprint.
