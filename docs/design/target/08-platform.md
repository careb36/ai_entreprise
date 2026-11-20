# 08. Platform: fewer parts, each with a job

Part of the [target architecture](README.md).

## Services

| Service | Target | Change |
|---|---|---|
| backend | stays | absorbs the janitor's jobs as scheduled tasks |
| frontend | stays | — |
| postgres (pgvector) | stays | the only database |
| nats (JetStream) | stays | subjects cleaned (below) |
| llm-proxy | stays | writes the `model_calls` ledger ([06](06-evidence-store.md)) |
| workspace daemon | stays (host); docker profile stays opt-in | sandbox protocol ([02](02-sandbox.md)) |
| neo4j | **removed** | [06](06-evidence-store.md) |
| jaeger | **opt-in** compose profile `observability` | — |
| janitor | **removed** as a container | its jobs run in the backend |

From eight always-on containers to five.

## Removed code

| What | Evidence | Note |
|---|---|---|
| Persona LangGraph: `producers/graph.py`, `graph_nodes.py`, `graph_agents.py`, `agent_worker.py`, `openproject_*`, `/v1/generate`, `Generate.tsx` | `AGENT_GRAPH_ENABLED=false` (`config.py:282`); 0 graph runs; the sprint kickoff publishes a `workspace.generate` story nobody consumes (`routers/sprint.py:251-267`, `agent_worker.py:140`) | the kickoff publish goes too |
| LangChain stack: `langchain`, `langsmith`, `langgraph`, `langchain-openai`, `langchain-core`; `model_factory.py`'s `ChatOpenAI` | `langchain` and `langsmith` have 0 imports; the rest serve the graph and Engram | one client: `LLMProxyClient` |
| Neo4j and Engram | [06](06-evidence-store.md) | |
| Dead modules: `workspace/sandbox_manager.py`, `workspace/sandbox_http.py`, `contracts/sandbox_schemas.py`, `workspace/workspace_snapshot.py`, `platform/idempotency.py`, `management/rsi_cycle_steps.py` (only tests import it) | no production import | `rsi_cycle_steps`' size and budget caps move into the candidate loop ([07](07-learning.md)) |
| `performance_metrics` table | never written | |
| Unused dependencies: `opentelemetry-instrumentation-fastapi`, `-requests`, `-httpx` (backend), `python-dotenv` (proxy), `moment`, `date-fns`, `react-big-calendar` (frontend) | 0 imports | |
| The quality gate | [05](05-acceptance.md) | |
| `prune_glassroom` | [06](06-evidence-store.md) | |

## Optional modules (off by default, outside the core path)

A module is a folder whose routers, loops and pages register only when its
flag is on, with its tests kept green. Off by default:

- Manager, Support and Reviewer agents (`services/management`); the
  Reviewer's ingestion of external runs is the first to come back, since it
  serves interchangeable producers.
- Chat integrations (`chat_*`).
- Documentation packs (`planning/project_docs`, about 13,000 lines).
- Bench as a developer tool (its scorecards still feed routing,
  [07](07-learning.md)).
- The Electron shell.

SSO, access reviews, WSTG and company standards stay in the core: they are
enterprise requirements and part of the evidence.

## Observability

- **Traces**: OpenTelemetry in the backend (FastAPI and the worker's stages
  as spans: claim, run, verify, accept) and in the proxy (exists). Exported
  to Jaeger when the `observability` profile is on, else nowhere.
  `telemetry.py` is configured at startup, not as a side effect of
  importing the graph (today `graph_agents.py:23`).
- **Metrics**: the evidence is the measurement (task events, verifications,
  `model_calls`); `/metrics` either exports those through OTel or is
  removed. Nothing scrapes it today.
- **KPI rows** in the audit log stay: they are evidence, not telemetry.

## NATS subjects

Kept: `task.assign`, `workspace.deliver(ed)`, the run-log object store,
`workspace.*` request subjects, `glassroom.*`. Removed: `task.update`,
`audit.write` (documented, unused), `system.maintenance.*` (published,
never consumed). The header of `nats_client.py` is regenerated from a
single list, checked by a test.

## Configuration

Removed variables: `NEO4J_*`, `AGENT_GRAPH_ENABLED`, `DELIVERY_TESTS_ENABLED`
(replaced by the acknowledgement, [01](01-verification.md)),
`DEVELOPER_TOOL_ROUNDS` (replaced by `RUN_TOKEN_BUDGET`,
`RUN_WALL_SECONDS`), `AUTOPILOT_MAX_REWORK_CYCLES` (replaced by
`MAX_REWORKS`), `CODE_GRAPH_STORE=neo4j`. New defaults:
`DELIVERY_SANDBOX=container`. `docs/CONFIGURATION.md` is regenerated and a
test checks that every variable read in code is documented and every
documented one is read.

## Invariants and their tests

| Invariant | Test |
|---|---|
| No import of removed packages | `check_architecture.py` denied-imports list |
| Every config variable read is documented, and vice versa | `test_configuration_doc.py` |
| Every NATS subject published has a subscriber, and vice versa | `test_nats_subjects.py` |
| An optional module off registers no route, loop or page | `test_optional_modules.py` |
