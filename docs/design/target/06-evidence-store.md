# 06. Evidence store: one database, lineage as a query

Part of the [target architecture](README.md). Owners: `tasks` (task
events), `platform` (audit log, anchors), `evidence` (verifications).

## What exists and is right

- **Task events** (`models/event.py:20-39`): one hash chain per task
  (`task_events.py:190-219`): `seq`, `prev_hash`, `chain_hash` over
  company, sprint, task, kind, actor, run, verification, status, payload
  and time, HMAC with `AUDIT_SIGNING_KEY` (else `unsigned:sha256`),
  written under an advisory lock (`seal`, `:244-263`), checked by
  `verify_chain` (`:425-460`) and by the independent `history_check.py`.
- **Audit log** (`models/audit.py:17-63`): one chain per company
  (`audit_chain.py:63-125`), each row's `decision_signature` an HMAC
  (`audit_signing.py:73`).
- **Anchors** (`models/audit_anchor.py`): the audit chain's head anchored by
  webhook, RFC 3161 timestamp or a customer's Ed25519 key, on a cadence and
  at sprint completion or release (`services/integrations/anchoring.py`).
- **Verifications** and **runs** (`models/agent_run.py`), linked to events
  by `task_events.run_id` and `verification_id`.

This is the evidentiary spine. It stays, and it is the **only** store of
evidence.

## Gaps

1. **Task-event chains are not anchored.** Only the audit chain's head is
   (`audit_anchors.head`, `:103`). A rewrite of a task's whole chain with
   the signing key would not be detectable from outside.
2. **The janitor can break the chains.** `prune_glassroom`
   (`backend/janitor/main.py:256`) deletes task events of closed sprints
   without a chain check. It is off by default, but it exists.
3. **Model calls are not linked to runs** (see [04](04-agent-runtime.md)).
4. **There is no record of the model the gateway served** per call beyond
   the turn's audit row; the proxy keeps no ledger, and the task worker's
   calls carry no business unit, so the proxy's quota write never happens
   for them (`llm-proxy/quota.py:74-86`).
5. **A second, empty lineage store.** Neo4j holds one node. Engram nodes are
   written only by the persona graph (off) and at sprint close (never
   reached); no production caller passes `related_semantic_refs`, so
   `MODIFIED_BY` edges are never written, and `GET /v1/enterprise/lineage`
   (`routers/enterprise.py:334-356`) returns nothing.

## Design

### Anchor every chain

The anchoring statement covers a **Merkle root of every chain head** of the
company at that moment: the audit chain head, each task chain head and each
run chain head ([04](04-agent-runtime.md)'s `run_events`). The statement
format gains `heads_root` and `heads_count`; the leaf list is stored so any
head can be proven against an anchor. Cadence and triggers stay.

### Retention never breaks a chain

Deleting events is replaced by **sealing and archiving**: a closed sprint's
task chains can be exported (JSONL with the chain fields, plus the anchor
proof) and then deleted only as whole chains, with a tombstone event on the
sprint's chain that records the archive's sha256 and where it went.
`prune_glassroom` is removed; the janitor's other rules stay (outbox,
notifications, KPI turns that are not chained).

### Model calls as observations

The gateway is the only party that sees the call, so it is the right
observer. Each call the proxy serves writes one row to a `model_calls`
ledger (in the backend's database, through a small authenticated endpoint
or NATS subject, so the proxy needs no database credentials beyond its
quota write):

| `model_calls` | |
|---|---|
| `id`, `company_id`, `run_id` (from a header the backend sends), `turn_seq` | |
| `requested_model`, `served_model`, `provider`, `fallback_from` | what the proxy decided |
| `input_tokens`, `output_tokens`, `reasoning_tokens`, `cost_micros` | as the provider reported them |
| `request_sha256`, `response_sha256` | computed by the proxy |
| `started_at`, `duration_ms`, `status` | |

The run's turn events reference the `model_calls` row. The answer to "with
which model" is the proxy's observation, never the producer's claim (an
external producer's reported model stays in `claims`).

### Lineage as queries

The questions the Engram graph was meant to answer, answered from Postgres:

| Question | Query over |
|---|---|
| Who produced this file's current content, with which model, from what context? | `run_events` (edit/create of the path) → `agent_runs` → `model_calls` → the run's context sections |
| Which decisions led to this task? | `task_relations`, `backlog_items.covers` → specification → architecture decisions |
| Who accepted it, on what evidence? | `task_events` (`approved_by_person`, `accepted_unverified`, the decision table's move) → `verifications` |
| What else touched these files? | `run_events` paths across runs, `code_graph_*` for dependents |
| Prove it | the chain proofs of the rows above against an anchor |

Delivered as `GET /v1/lineage?path=…|task=…|run=…`, a set of recursive
CTEs in `services/tasks/lineage.py`, and the existing `/lineage` page
rebuilt on it.

### Removing Neo4j

Callers to remove or reroute (from the inventory):

- `database.py` (driver, schema), `lifecycle.py` (connect retry, app state),
  `memory_client.py` graph half, `services/platform/engram_processor.py`,
  `memory_graph.py`, `healthcheck.py` and `capabilities.py` entries,
  `company_service._seed_neo4j`, `code_graph_neo4j.py` and the `neo4j`
  option of `CODE_GRAPH_STORE`, `producers/graph.py` (removed with the
  persona graph, [08](08-platform.md)), `worker/prompt.py` memory fetch and
  `worker/close.py` engram burn (replaced by [07](07-learning.md)).
- Endpoints: `/v1/enterprise/lineage` (replaced by `/v1/lineage`),
  `/memory/search` and `/memory/store` (moved to the knowledge store).
- Frontend: `Lineage.tsx` (rebuilt), the `neo4j` status pill.
- Config and deploy: `NEO4J_*`, the compose service and volumes,
  `scripts/infra_checks/neo4j_suite.py`, `pyproject.toml` dependency.
- Tests: about twenty files reference it, all with mocks; none needs a live
  Neo4j. They change with the callers.

## Data model

- `model_calls` (new), `run_events` (new, [04](04-agent-runtime.md)).
- `audit_anchors.statement` gains `heads_root`, `heads_count`; table
  `anchor_leaves(anchor_id, chain_kind, chain_key, head_hash)`.
- `chain_archives(company_id, sprint_id, sha256, location, created_at, by)`.

## Invariants and their tests

| Invariant | Test |
|---|---|
| No code path deletes a chained row except a whole-chain archive | `test_retention_chains.py` (scans janitor and services for deletes on chained tables) |
| Every chain head is under an anchor after the cadence runs | `test_anchor_heads.py` |
| Every model call of a run has a `model_calls` row with the served model | `test_model_calls_ledger.py` |
| Lineage of a file returns run, model, context, acceptance | `test_lineage.py` (fixture sprint) |
| No import of `neo4j` remains | `scripts/check_architecture.py` rule (dependency denied) |

## Migration

Phase 4 of [09](09-migration.md) for Neo4j; the ledger and the anchoring of
all heads in Phase 2 with `run_events`; the retention fix in Phase 0 (it is
a latent integrity bug).

## Risks

- **A company with legacy Neo4j data.** An export script writes it to JSONL
  before the service is removed; nothing in the current deployment holds
  any.
- **Recursive queries on large histories.** Indexed by path, run and task;
  bounded depth; the UI pages them.
