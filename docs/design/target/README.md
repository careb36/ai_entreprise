# Target architecture (2026-11-20)

The owner asked for the architecture La Fabrique should have, designed from
its goals and not from earlier decisions, kept where it serves and changed
where it does not. This folder is that design, the distance from today
measured on the live system, and the order of work. Nothing here is built
yet. This page is the overview; each component has its own document with
its data model, interfaces, invariants and their tests, migration and risks:

| # | Document | Decides |
|---|---|---|
| 01 | [Verification](01-verification.md) | No `verified` without an observation that it works |
| 02 | [Sandbox](02-sandbox.md) | A computer per task, isolated, with the project's toolchains |
| 03 | [Planning](03-planning.md) | Every task carries checks a machine can run and the capabilities it needs |
| 04 | [Agent runtime](04-agent-runtime.md) | One agent with a shell, a token budget, condensed history, its trajectory recorded |
| 05 | [Acceptance](05-acceptance.md) | Done is decided by evidence; the model reviewer advises |
| 06 | [Evidence store](06-evidence-store.md) | Postgres only, every chain anchored, lineage as a query |
| 07 | [Learning](07-learning.md) | One knowledge store, learning at done, one loop on measured metrics |
| 08 | [Platform](08-platform.md) | Five containers, removals, optional modules, observability |
| 09 | [Migration](09-migration.md) | The order of work, phase by phase, with exit criteria |
| 10 | [Threats](10-threats.md) | STRIDE over the boundaries that change |

## 0. The finding that frames it

On 2026-11-20 the factory's own company held 66 verifications. **None of them
contains a test run.** The checks that ran were `artifact_nonempty`,
`claimed_files_present`, `claimed_tests_evidenced`, `context_read`,
`files_written`, `grounded`, `standards`, `tools_used` and `risk_tier`. The
deployment had `DELIVERY_TESTS_ENABLED=false` (also the default,
`backend/app/config.py:62`), `DELIVERY_SANDBOX=host` and
`DELIVERY_SANDBOX_IMAGE=python:3.12-slim`, an image without Poetry, Node or
git, which cannot run this repository's suites.

The mechanism is an omission: with tests off the delivery writes no
`test_run`, the Verifier adds `tests_run` only when `test_run` is present
(`services/evidence/verification.py:404`), and the verdict is computed over
the checks present (`:374-380`), so a missing check reads as a passed one
([01](01-verification.md)).

So "verified" meant "the files exist and the imports resolve", and what moved
a task to done was QA's `APPROVED:`: one model call, capped at 600 tokens
(`services/loop/answers.py:19`), asked for "a brief review (2-3 sentences)"
(`services/loop/worker/review_prompt.py`). One model's opinion of another
model's work decided the outcome. That is the looping seen in sprint 3 (tasks
sent back up to 9 times) and the opposite of the product's promise.

Nothing warned. A single environment variable emptied the core of the
product, silently. **Principle zero of this design is that this cannot
happen again by construction, not by configuration.**

## 1. What the architecture is for

1. **Produce the work** of an IT project (software first; data, ML, docs,
   automation next) with interchangeable producers: the platform's own
   agent, a CLI agent (Claude Code, Codex, OpenHands), or a person.
2. **Prove what was done** by observation: who produced it, with which
   model, from which context, what the platform itself measured, who
   accepted it. A claim and an observation never share a field.
3. **Learn** from what was observed, not from what agents said: procedures
   and knowledge change only when metrics measured by the platform say so.
4. **Run where the customer is**: self-hosted, the code on the customer's
   machine, every model behind one gateway, regulated-industry ready.

Efficiency here means: the fewest model calls and handoffs per accepted
task, the fewest moving parts to operate, and no component that holds no
data or serves no decision.

## 2. The target, in one picture

```
 Person ─ Web app (React) ──REST/SSE──┐
                                      ▼
                        ┌─────────── Backend (FastAPI, one process type) ───────────┐
                        │ Spec & Plan  →  Run  →  Verify  →  Accept  →  Release     │
                        │      ▲                                   │                │
                        │      └──────────── Learn ◄───────────────┘                │
                        │ Evidence store (Postgres: events + hash chain, pgvector)  │
                        └──────┬───────────────────────┬────────────────────────────┘
                               │ NATS (JetStream)      │ HTTP
                               ▼                       ▼
            Workspace daemon (customer machine)    Model gateway (llm-proxy)
              └ per-task sandbox container           └ every provider; the
                (shell, files, tests, app)             observed model + tokens
```

Seven responsibilities, each with one owner:

| # | Responsibility | Owner | One-line rule |
|---|---|---|---|
| 1 | Spec & plan | planning | Every task carries checks a machine can run, and the capabilities it needs |
| 2 | Run | loop + tools + producers | One agent per task, in a sandbox, with a shell and the tests, until its own checks pass or its budget ends |
| 3 | Verify | evidence | The platform re-runs the checks itself, on the committed branch, in a fresh sandbox |
| 4 | Accept | loop | Done means `verified`, or a person's acceptance recorded as such; never a model's verdict alone |
| 5 | Release | release | Integration branch, a person's review, merge or publish |
| 6 | Learn | learning | Metrics measured by the platform keep or revert procedures and knowledge |
| 7 | Record | tasks + platform | Every action and observation is an event in a hash chain; lineage is a query |

## 3. The pieces, and why each is the best choice

### 3.1 Spec & plan: checks first (from Kiro, Copilot agent)

- A specification's requirements carry Given/When/Then criteria (built,
  `models/specification.py`). New: **each
  task the planner emits names its checks**: an acceptance test to write
  first, a command whose exit status decides, or a measurable threshold for
  non-code work (a metric on a held-out set for ML, a link check for docs).
  A task with no runnable check is refused at planning, not discovered at
  review.
- Each task names the **capabilities** it needs (shell, edit, run tests,
  browser, network) and the planner refuses an assignee whose profile lacks
  them. Sprint 3's task 18 (the Architect, who has no shell, asked to run
  scripts) is a planning error caught at planning.
- Duplicate detection (built, #769) stays.

### 3.2 Run: one agent with a real computer (from OpenHands, SWE-agent, Codex)

The field converged: one capable agent with a good agent-computer interface
and a feedback loop against reality beats a chain of personas.

- **Per-task sandbox container** started by the daemon from the task's
  worktree, with the project's toolchains (an image built from the stack
  profile: Python+Poetry, Node+npm, git, plus what the project declares).
  Host mode exists only behind an explicit, recorded acknowledgement.
- **Tools**: shell (inside the sandbox, policy-checked), read/search/edit
  with a large read window, run the task's checks, the repository map, the
  company's MCP tools. The agent runs the tests *before* it says it is done
  and iterates on failures.
- **Budget by tokens and wall-clock, not by rounds.** Today 8 rounds
  (`DEVELOPER_TOOL_ROUNDS`) end with a forced answer without tools
  (`services/tools/mcp_tools.py:334-338`), which is where "I could not
  finish re-reading every file before the budget ran out" came from.
- **History condensed, not stubbed** (OpenHands' condenser): a running
  summary of what was read and decided replaces one-line stubs that force
  re-reading.
- **Edits, not rewrites**: the edit tool or SEARCH/REPLACE everywhere,
  including rework instructions (today the gates ask for "every file in
  full", `worker/review.py:293`, `worker/quality_gate.py:108`).
- **Personas become profiles**: a system prompt, a tool set and permissions.
  Developer, DevOps, DataEngineer, TechWriter are profiles of the same agent.
  The Architect is a planning-time profile and an optional consult, not a
  call on every rework.
- **The trajectory is the event stream**: every action and observation of
  the agent is recorded as it happens (OpenHands), so the evidence of a run
  is its log, not its final message.
- Interchangeable producers (console CLIs, external agents, a person) enter
  at the same seam and face the same verification.

### 3.3 Verify: the platform runs it (from Copilot agent, Codex)

- After the agent stops, the platform runs **the task's checks, the affected
  suites, lint and types** on the committed branch in a fresh sandbox. The
  agent's own test run is a claim; this run is the observation.
- Verdicts stay three: `verified`, `refuted`, `unverifiable`. **Fail-closed**:
  a code delivery with no test observation is `unverifiable`, never
  `verified`. Deterministic checks decide; no model decides a verdict.
- The current deterministic checks (files by sha256, grounding, standards,
  protected paths, risk tier, acceptance tests intact) stay.

### 3.4 Accept: deterministic gate, model as reviewer

- `verified` and the risk tier decide what happens: low risk and verified →
  done; higher tiers → a person accepts, with the evidence in front of them.
- The model reviewer reads **the branch diff (built on
  `fix/qa-reviews-task-branch`) and the Verifier's checks and test output**,
  with read tools on the branch. Its findings are comments a rework or a
  person acts on. It can ask for work; it cannot approve on its own.
- One rework budget per task (today three counters, each allowing 2, plus
  retries and recoveries, `qa_review.py:53-60`, `review.py:44`).

### 3.5 Record: one evidence store

- **Postgres only**: task events with their hash chain, runs, observations,
  verifications, the audit log with anchors, pgvector for retrieval. Claims
  and observations in separate columns or tables, as today.
- **Lineage is a query** over events, relations and runs (recursive CTEs),
  not a second database. Engram nodes in Neo4j were the October design for
  per-decision lineage; the hash-chained task events now do that job, on
  the path every sprint takes, and Neo4j holds one node.
- The model gateway records **the model and tokens it observed** for each
  call: the answer to "with which model" is an observation, not the
  producer's claim.

### 3.6 Learn: from observations

- The metrics the platform measures per task and sprint (verified on first
  attempt, reworks, refutation reasons, tokens and time per accepted task)
  are the inputs. Procedures and lessons change through the amendment's
  keep-or-revert loop on those metrics (RSI folds into this: one loop, not
  two).
- **One knowledge store**: wiki pages, lessons and memory as rows with
  embeddings in pgvector, retrieved per task within a budget. Today three
  mechanisms exist and all are empty, because they are written only when a
  sprint completes and none has.
- Learning also happens **during** a sprint: a verified task writes its
  lesson then, not only at close.
- Bench scorecards feed model routing (which model for which profile),
  as observations.

### 3.7 Platform

| Concern | Choice | Why |
|---|---|---|
| Backend | One FastAPI service, contexts with the checked dependency rule | Already right; the rule is enforced in CI |
| Bus | NATS JetStream | The daemon lives on the customer's machine; durable queues and request/reply without opening ports |
| Models | The llm-proxy as the only gateway | One point for keys, quotas, the observed model and tokens |
| Store | Postgres 16 + pgvector | One database to back up, restore and audit |
| Sandbox | Container per task, image from the stack profile | Isolation and the project's toolchains |
| Observability | OpenTelemetry, Jaeger as an opt-in profile | One path instead of three |
| Retention | A scheduled job in the backend | One place for the rules |

## 4. From today to the target

### Keep (it serves the target as built)

Evidence store and hash chain, Verifier and its deterministic checks, risk
tier, protected paths, specifications with Given/When/Then criteria, contexts and the
dependency rule, workspace daemon and NATS, llm-proxy, Git workflow and
local landing, integration review, board notes, outbox and webhooks,
console producers, SSO and access reviews (enterprise requirements),
company standards, duplicate detection, Glassroom (as a view).

### Wire (built and useful, not on the path)

| What | Today | Change |
|---|---|---|
| Tests on delivery | Off; 0 test runs in 66 verifications | On by default with the container sandbox; fail-closed when off |
| `run_tests` for the agent | Never offered (needs the above) | Offered always; the agent iterates before delivering |
| Verifier output to the reviewer | Not shown | Shown, with the test output |
| Branch diff to the reviewer | Latest attempt only | The branch (`fix/qa-reviews-task-branch`) |
| Knowledge (wiki, lessons, memory) | Wired, empty | One store, written as tasks are verified |
| Bench scorecards | Read only by `/bench` | Feed model routing |
| Code graph | Skipped once a task has a worktree | Used from the daemon's live index in every case |

### Simplify (two mechanisms for one job)

| Today | Target |
|---|---|
| OTel/Jaeger + Prometheus `/metrics` (nothing scrapes it) + audit-log KPI rows | OTel for traces; the KPI rows stay as evidence; drop `/metrics` or export it through OTel |
| `LLMProxyClient` and LangChain `ChatOpenAI` | `LLMProxyClient` only |
| Three rework counters | One budget |
| Wiki, memory, lessons | One knowledge store |
| RSI and the procedures loop | One learning loop |
| Janitor container + in-backend janitor loops | Scheduled jobs in the backend |

### Remove (no data, no caller, or replaced)

| What | Evidence |
|---|---|
| LangGraph persona graph, `/v1/generate`, Generate page, OpenProject client | `AGENT_GRAPH_ENABLED=false`; 0 graph runs; the kickoff still publishes a `workspace.generate` story nobody consumes (`routers/sprint.py:251-267`, `agent_worker.py:140`) |
| `langchain`, `langsmith`, then `langgraph`, `langchain-openai`, `langchain-core` | 0 imports for the first two; the rest leave with the graph and Engram |
| Neo4j and Engram | 1 node; written only by the graph (off) and at sprint close (never reached); lineage moves to Postgres queries |
| Dead modules: `workspace/sandbox_manager.py`, `sandbox_http.py`, `contracts/sandbox_schemas.py`, `workspace_snapshot.py`, `platform/idempotency.py`, `management/rsi_cycle_steps.py` | No production import |
| `performance_metrics` table | Never written |
| Unused deps: `opentelemetry-instrumentation-*` (never called), `python-dotenv` (proxy), `moment`, `date-fns`, `react-big-calendar` | 0 imports |

### Demote (optional modules, off by default, out of the core)

Manager, Support and Reviewer agents; chat integrations; documentation
packs (13,000 lines, the largest non-core subsystem); bench as a dev tool
(its scorecards still feed routing); the Electron shell.

## 5. Order of work

The full plan, with every step and each phase's exit criterion, is
[09](09-migration.md). In short, each step is a small pull request with its tests.

**Phase 0: no silent "verified" (before sprint 3 resumes)**
1. Land `fix/qa-reviews-task-branch`.
2. Fail-closed: a code delivery without a test observation is
   `unverifiable`; `/health` reports `degraded` when tests are off; a sprint
   does not start in that state without a person's recorded acknowledgement;
   an invariant test fails CI if any path yields `verified` without a test
   run.
3. Sandbox image from the stack profile (Python+Poetry, Node+npm, git);
   container mode by default; tests on.
4. The reviewer sees the Verifier's checks and test output; one rework budget.

**Phase 1: tasks that can be checked**
5. The planner emits checks and capabilities per task; refuses a task with
   no runnable check or an assignee without the capabilities.

**Phase 2: one agent with a computer**
6. Shell in the sandbox for the agent; budget by tokens and time;
   condensed history; edits in rework.
7. Personas as profiles; the Architect consult at planning and on request.
8. The trajectory recorded as the run's event stream.

**Phase 3: accept by evidence**
9. Done from `verified` plus risk tier; the model reviewer advisory.

**Phase 4: remove and simplify**
10. The graph, LangChain, OpenProject, the dead modules and dependencies.
11. Neo4j and Engram; lineage queries over Postgres.
12. One observability path; retention in the backend.

**Phase 5: learning**
13. One knowledge store, written when a task is verified.
14. One learning loop on measured metrics; bench scorecards into routing.

## 6. What was taken, and from where

- **Kiro**: requirements with acceptance criteria, design and tasks before
  code; here, checks named per task and validated before the sprint starts.
- **GitHub Copilot coding agent**: CI as the evidence of a run; here, the
  platform's own run of the checks decides.
- **OpenAI Codex cloud**: a sandboxed run with the commands and logs cited;
  here, the verification record cites them.
- **OpenHands**: a container runtime per session, the trajectory as an event
  stream, the history condenser.
- **SWE-agent**: the agent-computer interface (large read windows, an edit
  tool with feedback) matters more than the persona.
- **Devin, Factory**: parallel agents per task and enterprise execution,
  local or cloud; the per-task sandbox makes both possible here.

## 7. Risks

- **Container sandboxes need Docker on the customer's machine.** Host mode
  remains, behind an acknowledgement, and the evidence records which mode
  ran.
- **Running the suites costs time per task.** Affected-tests selection
  (`scripts/affected_tests.py`) exists and is reused.
- **Removing Neo4j removes the graph UI of lineage.** The same questions are
  answered by queries; the UI is rebuilt on them if needed.
- **Fewer model calls per task means one model's quality matters more.** The
  verification is what bounds that risk, which is the reason it comes first.
