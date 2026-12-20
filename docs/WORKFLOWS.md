# Workflows per board column: a design

> **Status: proposal, 2026-11-09; slice 1 built, 2026-12-08; slices 2 and 3
> built, 2026-12-16; slices 4 and 5 built, 2026-12-17; slices 6 and 7
> built, 2026-12-18; slices 8 and 9 built, 2026-12-20 (issue #829).** The owner's decisions are in
> [§9](#9-decisions) and applied throughout. Code ships in slices (§7).
> Built: the built-in defaults as data, the closed list of step types, the
> validator, the terminal guard as a function and a read-only projection
> with the task page's Workflow panel ([§7.1](#71-what-slice-1-built));
> stored, versioned definitions per company, `POST .../validate`, an
> Owner-only activation and the Company → Workflows page
> ([§7.2](#72-what-slice-2-built)); the engine: the task worker runs the
> active work version of a task's kind, pinned when the task starts and
> re-checked by its sha256 before every use, with the terminal guard on
> `done` and a workflow without review closing on evidence
> ([§7.3](#73-what-slice-3-built)); custom board columns as views over the
> six statuses, a Manager's, with Board → Columns
> ([§7.4](#74-what-slice-4-built)); an Owner's bindings of a work workflow
> to a `todo` column and a task kind, read by the engine at the claim, a
> definition's budgets within the ceiling, and no removing a bound column
> or deactivating a bound workflow ([§7.5](#75-what-slice-5-built-so-far));
> reviews by several roles one after another, and an `approve` step that
> holds every delivery or narrows the Manager policy, never widening it
> ([§7.6](#76-what-the-second-part-of-slice-5-built)); `notify` steps through
> the webhook outbox, rework counted per source, and the history checker's
> rule that a task with several reviews closes only after every one
> approved ([§7.7](#77-what-the-third-part-of-slice-5-built)); each work
> version measured by the board's numbers over its pinned tasks, and
> reverted by the platform to the version an Owner had activated before it
> when clearly worse ([§7.8](#78-what-the-first-part-of-slice-6-built));
> the ScrumMaster's proposed versions, drafts with their proposer that only
> an Owner activates ([§7.9](#79-what-the-second-part-of-slice-6-built));
> reviews side by side, each branch's verdict recorded with its step and
> joined by the platform ([§7.10](#710-what-slice-7-built)); after-done and
> sprint workflows an Owner binds to the `done` point and the sprint's close,
> pinned on their own runs, each step's outcome recorded and never moving a
> task ([§7.11](#711-what-slice-8-built)); a `produce` step that requires the
> console producer, which the model never replaces
> ([§7.12](#712-what-slice-9-built)).
> With nothing bound or active the worker runs the built-in, which is
> today's loop, byte for byte, and with no column the board is today's.
> Remaining: what §7.11 and §7.12 leave.

The goal: let a company configure the steps a task goes through, per board
column, task kind or sprint close, without weakening the rules in
[`POSITIONING.md`](POSITIONING.md). Claims are never evidence, the Verifier
and the numbers decide, and a person approves where the policy says so.

The idea comes from Aixle Flow (Apache 2.0), read as data only; none of its
code was run.

## Summary

- Today the loop is one fixed sequence in code. The design writes it as
  data: a small DAG of typed steps, bound to a board column, a task kind or
  the sprint's close.
- Step types are a closed list in code. The rules live in a validator and
  in a terminal guard on `done`, not in the graph. `verify` and the guard
  are mandatory; QA's `review` is optional.
- Only an Owner activates a workflow. Custom columns are views over the six
  statuses. Each version is measured and reverts if clearly worse.
- With no configuration, the built-in default equals today's loop.

## 1. What is taken from Flow

Taken, and to be named in the pull requests:

- versioned definitions, with the version pinned on each run;
- `after` edges with a cycle check that names the path;
- ready-set scheduling, with an unsatisfiable graph treated as a failure;
- a retry as a new attempt that carries its count and earlier errors;
- one binding per column, and no retiring a definition that is still bound;
- the database as the authority, with wake-ups that are not verdicts.

Not taken: see §8.

## 2. What La Fabrique has today

The task worker (`services/loop/task_worker.py`; `docs/SPRINT_LOOP.md`)
runs claim, optional Architect advice, produce, text gate, deliver, install
and tests on the daemon, verify, delivery gate, QA review, holds, close,
and after done the sprint integration, local merge and publish.

It already has most of Flow's model: edges between tasks
(`BacklogItem.depends_on`), approval gates (the holds), retries (rework
budgets), durable resumption (Postgres, JetStream, advisory locks,
`recover_stale`) and an approval record (chained `TaskEvent`s with an
actor). What it lacks is a way to **configure the order and set of steps
inside a task**.

## 3. The proposed model

### 3.1 A workflow is a small DAG of typed steps

A definition is JSON: a name, a version and a list of steps. Each step has a
`key`, a `type`, `after` (the keys it depends on) and a `config` limited to
the fields its type allows.

```json
{
  "name": "fabrique.default",
  "version": 1,
  "applies_to": {"kind": null},
  "steps": [
    {"key": "produce",  "type": "produce",   "after": [],           "config": {"role": "Developer", "producer": "llm"}},
    {"key": "tests",    "type": "run_tests", "after": ["produce"],  "config": {"install": "profile", "app_check": "deployment"}},
    {"key": "verify",   "type": "verify",    "after": ["tests"]},
    {"key": "qa",       "type": "review",    "after": ["verify"],   "config": {"role": "QA"}},
    {"key": "accept",   "type": "approve",   "after": ["qa"],       "config": {"when": "guard"}}
  ],
  "limits": {"rework": 2, "review_failures": 3}
}
```

**Rework is not an edge.** A send-back ends the current attempt. A new
attempt starts at the nearest upstream `produce` and counts against its
budget. The graph stays acyclic and the loop stays bounded.

Every workflow ends in an implicit terminal guard, `close`. A company cannot
place, configure or remove it.

| Lifecycle | Allowed types | Required | May change completion |
|---|---|---|---|
| work (`todo` column, kind) | `produce`, `run_tests`, `verify`, `review`, `approve`, `notify` | `produce`, `verify` | only through `close` |
| after done (`done` column) | `publish`, `notify` (no local merge: §7.11) | none | never |
| sprint close | `integrate`, `publish`, `notify` | `integrate` | never |

In a work workflow, `review` and `approve` are optional. `run_tests` is
required while the company runs delivery tests; the validator adds it back.
After-done and sprint workflows consume a run already accepted. Their
failures are recorded on their own rows and never move a task out of
`done`.

### 3.2 Step types and their evidence

Each type declares in code what it consumes and produces, and whether each
item is a claim or an observation. A workflow cannot change this.

| Type | Actor | Produces | May decide |
|---|---|---|---|
| `produce` | a role; `producer: llm` (today's) or `console` (required, §7.12) | claims (answer, files, summary); observations recorded by the backend (tool calls, the daemon's write reply) | nothing; the text gate may send back |
| `run_tests` | the daemon | observations: install and test results, criteria, app check, sandbox report | nothing |
| `verify` | the Verifier | the `Verification` (verdict, checks, `risk_tier`) | the delivery gate: send back or block |
| `review` | a role (QA by default) | claim: `APPROVED:` or `NEEDS WORK:` | send back; never closes alone |
| `approve` | a person, or the Manager agent under a narrowed policy | a decision event or `ManagerDecision` | accept or send back |
| `integrate` | the daemon | `SprintIntegration` | nothing about a task |
| `publish` | the daemon, under a `publish` rule | `RunPublication` | nothing about a task |
| `notify` | the webhook outbox | a delivery record, not evidence | nothing; never blocks |

Only `verify` writes a `Verification`. No type writes an observation from a
claim. There is no script or custom type.

### 3.3 Parallel steps

Two steps with no path between them may run in parallel, if their type
allows it. `review` and `notify` are read-only and may. `produce` and
`run_tests` write to or run in the worktree and never run in parallel within
a task. A join waits for every branch; any `NEEDS WORK:` or refutation sends
the task back. Since slice 7 the engine runs reviews side by side: the
reviews of one ready set, which every later step waits for (§7.10).

### 3.4 Retries with limits

- Defaults equal today's. Since issue #766 that is **one** rework budget per
  task for every cause, `MAX_REWORKS` (default **3**, or the company's
  `max_reworks`), and **3** unusable answers per `review`
  (`MAX_QA_REVIEW_FAILURES`). The built-ins carry no `limits`, so these
  settings apply to them exactly as to today's loop (slice 1).
- Rework counts in one shared budget, as today
  (`limits.rework_counting: "shared"`). A counter per source (the text gate,
  the delivery gate and each reviewer, as before #766) is opt-in per
  workflow (`"per_source"`).
- A hard ceiling of **5** per budget, fixed in code. A company may lower a
  budget (to 0 for rework) or raise it to the ceiling. The ceiling binds the
  budgets a workflow sets; a built-in keeps the company's `max_reworks`
  within its own bounds (`contracts/company_limits`), as today.
- Infrastructure retries (daemon absent, lost lease) do not count.
- A spent budget always blocks and escalates to the ScrumMaster triage. No
  type may skip on failure, except `notify`, whose failure never affects the
  task.

### 3.5 Binding: columns, kinds and the sprint's close

**Custom columns.** A company may add columns such as "Design review". Each
maps to **exactly one** of the six statuses (`todo`, `in_progress`,
`in_review`, `done`, `blocked`, `discarded`), so a column is a view over a
status:

- Task events, the history checker, dependencies, the inbox and sprint
  closing read only the six statuses.
- A move between columns of one status changes no status and records no
  event. A move to another status's column is today's status move, with its
  rules.
- A custom column is a saved view
  ([`design/SAVED_VIEWS.md`](archive/design/SAVED_VIEWS.md)): a filter on its status,
  optionally refined, evaluated from the task projections.
- A column a binding names cannot be deleted until the binding is removed.

**Bindings.** A binding names a column and, optionally, a task kind:

| Binding point | Runs when | Default |
|---|---|---|
| a `todo` column | a task is dispatched or moved there | today's loop |
| a `done` column | a task closes `done` and lands there | nothing |
| `kind` | `BacklogItem.kind`, e.g. `acceptance_tests` | QA's test-writing variant |
| sprint close | the sprint closes | `integrate`, as today |

Only `todo` and `done` columns take a task workflow. A task workflow
resolves, most specific first, from the binding for `(column, kind)`, then
`(column, any kind)`, then (for `todo` only) the built-in for the kind, then
the built-in default. An unbound `done` column runs nothing.

**Versions and running tasks.** A run pins the definition's id, version and
server-computed sha256 when it starts. A new version applies to tasks
started after activation. A task in progress, including a waiting task that
is re-attempted, keeps its pinned version until it settles. A task carried
into another sprint is a new task. A sprint workflow pins its version at
close.

### 3.6 Measuring versions, proposals and reverts

Versions are measured as procedures are (`services/learning/procedures.py`),
by the board's numbers, never by a model:

- **Baseline.** On activation, the numbers of the last two completed
  sprints.
- **Measurement.** After two completed sprints of tasks pinned to the
  version: rework per task, blocked share, and first-attempt share.
- **Verdict.** `reverted` when rework per task rises by more than 0.25, the
  blocked share by more than 0.10, or the first-attempt share falls by more
  than 0.10. Otherwise `kept`. With fewer than two sprints, `unmeasured`.
- **Revert.** The platform reactivates the version it replaced, audited as
  `workflow_reverted`. It never activates anything the Owner had not
  activated before.
- **Proposals.** At a retrospective the ScrumMaster may propose a change in
  a fixed format. It becomes a draft in the inbox. Only an Owner activates
  it, at every autonomy level. A draft with the same sha256 as a reverted or
  rejected version is dropped. The sha256 compared is the backend's digest
  of the definition without its name and version (§7.9), since the backend
  sets the version and a new name changes no step.

The sprint workflow is measured on its integration outcomes. Its first
version is the built-in default.

## 4. Invariants a workflow can never break

Each is enforced twice: by the validator when a definition is saved or
activated, and by the engine and terminal guard at run time. Each has a
named refusal reason; `POST /v1/workflows/{id}/validate` returns them, and
activation is a 409 while any blocks.

| # | Invariant | How it holds |
|---|---|---|
| I1 | `verify` follows every `produce`. | Only `run_tests` may sit between them; `verify` cannot be turned off or skipped. At run time no step consumes the deliverable without a `Verification`, and `close` refuses `done` without one. |
| I2 | High risk always gets a person. | `close` reads `risk.is_high` and `person_acceptance_reason` from the latest Verification, whatever ran before. A workflow may add `approve` steps, never remove this hold. |
| I3 | The autonomy level still applies. | No workflow field reads or sets autonomy; `close` calls `sprint_control.needs_person_acceptance`. |
| I4 | Activation is the Owner's. | `change_workflow` joins `ALWAYS_ESCALATE`. The activate, deactivate and binding routes require the Owner role, so neither an API token nor the Manager agent can activate. |
| I5 | A step cannot mark a claim as evidence. | The registry fixes each type's inputs and outputs; `config` is schema-checked. Only `verification.py` writes a `Verification`. |
| I6 | The history checker still holds. | Every state change goes through `task_events.record`. `history_check.py` gains independent rules for the new payload fields and for `closed_on_evidence`. A property test runs random workflows through it. |
| I7 | A task always settles. | The graph is acyclic, every step reachable, every budget at most 5. An attempt that cannot proceed blocks for a person. |
| I8 | Dependencies between tasks are unchanged. | No workflow field touches `depends_on`; dispatch is gated before any workflow starts. |
| I9 | A step may narrow the Manager policy, never widen it. | `approve` takes `person_only` or a subset of the policy's rules. At run time only the intersection with the current policy applies. |
| I10 | No task closes on a claim. | `close` requires the latest Verification to be `verified`. Without `review`, the guard still decides whether a person must accept. |
| I11 | Custom columns are views over a status. | Bindings name only `todo` or `done` columns (or the sprint's close). Loop code reads only `BacklogItem.status`. |

## 5. Storage, resumption and API

**Tables**, each with a required `company_id`:

- `workflow_definitions`: name, version, scope (`task` / `sprint`), status
  (`draft` / `active` / `retired` / `reverted` / `rejected`), graph,
  server-computed `graph_sha256`, who created, proposed, activated and
  deactivated it, `supersedes_id`, and the measurement. An active version is
  never edited; `/revise` opens the next.
- `board_columns`: custom columns, each with one status.
  `BacklogItem.board_column_id` must match the card's status.
- `workflow_bindings`: point, column, optional landing column and kind,
  definition. Uniqueness uses two partial unique indexes, since NULL kinds
  would defeat a composite key.
- `task_workflow_runs`, `sprint_workflow_runs` and `task_step_runs`: the
  pinned version, state, attempt and timestamps. `(run_id, step_key,
  attempt)` is unique. (Built: `task_workflow_runs` for work, slice 3, and
  `release_workflow_runs` for after-done and sprint runs, with their steps,
  slice 8, §7.11.)

**Events stay the single writer.** Step rows are scheduling state and never
set a task's status. A finished step calls `workflow_engine.finish_step`,
which records the task event and updates the step row in one transaction.
The only new event kind is `closed_on_evidence` (actor `system`), for a task
closed without `review` on a verified run.

**Resumption without Temporal.** Postgres is the authority. Step attempts
advance through conditional updates; leases are advisory locks;
`recover_stale` resets idempotent steps (`run_tests`, `verify`, `review`)
and reads back side-effecting ones (`produce`, `publish`, `integrate`).
Temporal is not used: it is another cluster to host, needs replay-safe code,
and would be a second record outside the audit and event chains.

**Prerequisite for slice 3.** Synchronous `workspace.generate` deliveries
have no identity, so a blind retry could apply edits twice. Before the
engine ships: every delivery gets an id recorded before sending, the daemon
journals the reply under it, and a retry replays the reply or reconciles by
`workspace.hash`. An unclear result blocks for a person.

**API.** A Viewer reads, a Manager drafts, validates and edits custom
columns, and only an Owner activates, deactivates, rejects or binds. Routes
live under `/v1/companies/{id}/workflows`, `/v1/workflows/{id}`
(`validate`, `revise`, `activate`, `deactivate`, `reject`),
`/v1/companies/{id}/workflow_bindings`, `/v1/companies/{id}/board_columns`,
`/v1/tasks/{id}/workflow` and `/v1/sprints/{id}/workflow`. There is no new
approval endpoint.

## 6. UI

A Company → Workflows page lists definitions with their numbers. The editor
is an ordered list with `after` pickers; `verify` and `close` are locked
rows. A workflow without `review` says so. Board → Columns manages custom
columns, and the task page gets a Workflow tab linking each step to its run,
Verification and events.

## 7. Migration path in slices

Each slice ships on its own and leaves the product working.

1. Built-in default workflows as code, the validator, a read-only
   projection and the Workflow tab. No table, worker untouched.
2. Definitions, validation and Owner-only activation. Bindings not read yet.
3. The engine runs the defaults, after the delivery-identity prerequisite.
   Behaviour must be identical, checked by golden event sequences. Built
   without step rows or step-level resumption, so without the prerequisite
   (§7.3).
4. Custom columns, as views only.
5. Bindings, budgets within the ceiling, a second `review`, `approve`,
   `notify`, removing `review`, narrowing the Manager policy.
6. Measurement, revert and ScrumMaster proposals.
7. Parallel `review` branches.
8. After-done and sprint workflows configured.
9. The console producer.

Slices 1–4 change nothing about how work is done while nothing is
activated. Slice 3 lets an Owner run a version of today's loop with or
without QA's review (§9 decision 1, which needs `closed_on_evidence`); slice
5 brings the rest of what a company may change.

### 7.1 What slice 1 built

Issue #829. Nothing is stored and the worker is untouched.

- **The data and the rules** (`services/contracts/workflows.py`,
  `workflow_validation.py`, pure). `STEP_TYPES` is the closed list of §3.2,
  each type with what it consumes and produces as a claim, an observation, a
  decision (`approve`) or a record (`notify`), and how far it reaches into
  the worktree. `validate` returns every refusal of §4 by name (the shape,
  the types each lifecycle allows, the config each type allows, `after`
  references, budgets within the ceiling, a cycle with its path, the
  required steps, I1, and no two unordered steps sharing the worktree with a
  writer, after Bernstein's conditions) and adds `run_tests` back while
  delivery tests run. `definition_sha256` is the backend's own hash.
  `ready_sets` orders the steps and reports those that never become ready.
  `terminal_guard` is `close` as a function: no `verified` Verification,
  `refuse`; a review still to come, `wait`; a hold reason, `person`;
  otherwise `close`, by QA's approval or, with no review, `closed_on_evidence`.
- **The built-ins** (`builtin_for`): `fabrique.default` (`produce` by the
  assignee, `run_tests` while `DELIVERY_TESTS_ENABLED`, `verify`, QA's
  `review`, `approve` when the guard says so by a person or the Manager
  agent's accept rules), `fabrique.acceptance_tests` (the same, its criteria
  only need to run) and `fabrique.sprint_close` (`integrate`); an after-done
  point runs nothing. Each passes the validator unchanged.
- **The projection** (`services/loop/workflow_view.py`,
  `GET /v1/tasks/{id}/workflow`, Viewer): the definition that applies, its
  sha256 and validation, the budgets the loop applies with what the task
  used, each step's state in the task's latest attempt with its events, run
  and Verification, and the guard's reading. The guard's hold reasons come
  from `worker/review_hold.person_hold`, the function the review stage
  calls, so the guard shown cannot drift from the hold applied (§8).
- **The Workflow panel** on the task page (`components/TaskWorkflow.tsx`):
  the task page has panels rather than tabs, so the tab is a panel read when
  opened, like the event log. `verify` and the guard are locked rows, and a
  workflow without `review` says so.

Decisions made while building it: the defaults inherit today's settings
(§3.4, issue #766), so a company that configures nothing sees no change
(ISO/IEC 20000-1 change management); an `approve` step names `person_only`
or a subset of the policy's two accept rules (I9, NIST SP 800-53 AC-6); the
rule that no role reviews its own work stays in code, applied at run time
to every `review` (NIST SP 800-53 AC-5); a hold check that cannot be read is
shown as unknown, never as "no person needed" (POSITIONING.md rule 7).

Not in slice 1: the sprint's workflow projection (`/v1/sprints/{id}/workflow`,
with slice 8), the Company → Workflows page and `POST .../validate` (slice
2), `change_workflow` in `ALWAYS_ESCALATE` (slice 2, with activation), and
`history_check.py`'s rules for `closed_on_evidence` (with the engine, slice
3).

### 7.2 What slice 2 built

Issue #829. Definitions are stored and an Owner activates them; nothing
binds them and the worker is untouched.

- **The table** (`models/workflow.py`, migration
  `0072_workflow_definitions`): `workflow_definitions`, one row per version
  of a named workflow with its `company_id`, `lifecycle`, `status`
  (`draft`, `active`, `retired`, `rejected`), the graph, its
  `graph_sha256`, who drafted, activated and ended it, and `supersedes_id`.
  `(company_id, name, version)` is unique, and a partial unique index keeps
  one active version of a name per company. The proposer and the
  measurement of §3.6 come with slice 6; `reverted` with it (the
  measurement and `reverted` are built, §7.8; the proposer comes with the
  proposals).
- **The rules** (`services/loop/workflow_definitions.py`): the backend sets
  `version` and computes the sha256 over the definition as the validator
  keeps it (`run_tests` added back while delivery tests run), never reading
  either from the request. A version is never edited: a first version takes
  a name no version has, `revise` opens the next. A draft may hold refusals
  and is stored so it can be fixed, never activated: activation is a 409
  while the validator refuses anything (`workflow_invalid`, with the
  refusals) or the stored graph no longer matches its sha256
  (`digest_mismatch`). Activating retires the active version of the same
  name in the same transaction, through conditional updates. Names under
  `fabrique.` are the built-ins'. Every change is audited (`workflow_drafted`,
  `workflow_activated` with the version it replaced, `workflow_deactivated`,
  `workflow_rejected`).
- **The routes** (`routers/workflows.py`, §5): `GET` and `POST
  /v1/companies/{id}/workflows` (Viewer reads; a Manager drafts),
  `GET /v1/workflows/{id}` (Viewer), `POST /v1/workflows/{id}/validate` and
  `/revise` (Manager), `/activate`, `/deactivate` and `/reject` (a
  signed-in Owner; an API token is refused like a Manager).
  `change_workflow` joins `ALWAYS_ESCALATE`, so no Manager policy hands it
  to the agent (I4, §9 decision 2).
- **The page** (`pages/Workflows.tsx`, Company → Workflows,
  `/company/workflows`): the versions with their status, the validator's
  reading and sha256, the built-ins to start from, a JSON editor that saves
  drafts and revisions, Validate for a Manager, and Activate, Deactivate and
  Reject for an Owner only. It says that no binding is read yet. Every
  reading is the server's.

Decisions made while building it: activation is the Owner's alone, as §9
decision 2 says, without the four-eyes rule of company standards: the design
places it beside `delete_sprint`, and the audit trail records each change
(ISO/IEC 27001:2022 A.8.32 change management); a refused draft is stored
rather than turned away, so the editor can show and fix it, and the 409 on
activation is the gate (OWASP ASVS 4.0.3 V1.4, fail closed); a retired
version may be activated again by hand, the manual form of §3.6's revert;
`deactivate` and `reject` are Owner-only too, since a deactivation changes
what will run once bindings are read. Not in slice 2: `board_columns` and
`workflow_bindings` (slices 4 and 5), the editor's `after` pickers (§6; a
JSON editor until the engine runs definitions), the numbers per definition
(slice 6), and a ScrumMaster's proposals (slice 6).

### 7.3 What slice 3 built

Issue #829. The task worker runs the active stored definition; with nothing
active it runs the built-in, and the loop is today's, byte for byte.

- **What the engine runs** (`services/contracts/workflow_plan.py`, pure).
  `plan` reads a work definition the validator accepts: its steps in the
  order `ready_sets` makes them ready, which must be one step per set in
  the worker's stage order (produce, `run_tests`, verify, review, approve),
  a step that never becomes ready being a refusal, never skipped; whether it
  has a `review`; and, by name with the slice that brings it, what this
  engine cannot run yet: a `notify` step and `limits` (slice 5), a second
  step of a type (5), a `config` value other than today's (5; a
  `console` producer, 9, built in §7.12), parallel steps (7), an after-done or
  sprint-close lifecycle (8). So a stored version runs today's loop with two
  choices: whether QA reviews (§9 decision 1), and whether the `approve`
  step is written out (the guard asks a person either way, I2).
- **Resolution and the pin** (`services/loop/workflow_engine.py`, the table
  `task_workflow_runs`, migration `0075_task_workflow_runs`). Until bindings
  (slice 5) a company has one `todo` column, so an active work version
  replaces the built-in of the kind it applies to: one for
  `acceptance_tests` replaces QA's test-writing built-in, one with no kind
  the default for every other kind. When the worker claims a task
  (`worker/intake`), a task whose run started after the version's
  activation gets a pin: the definition's id, name, version, graph and
  sha256. A run starts at the first `claimed` event since the task was last
  done or discarded, so a re-attempt after a send-back or a person's hold
  keeps its pin, and a task already under way when a version is activated
  keeps the built-in (§3.5, decision 6). A built-in pins nothing.
- **Checked before use.** Every use (the claim, the review stage, the hold
  check, the task page) recomputes the sha256 of the pinned graph against
  the pin and the stored version, and asks `plan` again. A mismatch, a
  definition this engine cannot run, or two active versions for one kind
  block the task for a person (a `blocked` event with `needs_person` and
  `explicit_block`, never retried or reviewed again), end the pin
  `refused` and are audited `workflow_refused`. The engine never runs part
  of a definition and never falls back to the built-in for a version an
  Owner activated.
- **The terminal guard on `done`.** Under a pin, `worker/review_hold` adds
  the guard's own reason to the holds an approval meets: a latest
  Verification that is missing or not `verified` waits for a person (I1,
  I10). A built-in keeps today's rule, under which QA's approval closes an
  unverifiable delivery the delivery gate let through.
- **No review** (`worker/workflow_stage.py`, called by the review stage
  after the delivery gate and before QA). The guard decides on the latest
  Verification and the hold check QA's approval meets: no reason, the task
  closes `done` with `closed_on_evidence` (actor `system`, naming the pin
  and the Verification, the only new event kind); any reason, it waits for
  a person as a `risk_hold` a Manager accepts or sends back, its text
  saying no reviewer read it.
- **Activation** (`workflow_definitions`). `POST .../validate` answers what
  the engine cannot run (`engine`), and activation is a 409
  `engine_unsupported` while anything remains, or `kind_taken` while
  another active work version applies to the same kind.
- **The history checker** (`history_check.py`, I6). Each
  `closed_on_evidence` is checked on its own record: by the system, to
  `done`, after a delivery and with no hold since it, on a latest run that
  is `verified`, under a pin whose graph hashes (restated, not imported) to
  the sha256 the event names and has no `review`.
- **Readers.** The task page's Workflow panel shows the pinned version, or
  the active one a task not started will pin, and whether its check holds;
  the Workflows page shows what the engine cannot run yet.
- **Parity** (`tests/test_workflow_engine.py`). The existing sprint-loop
  tests run unchanged. With nothing active the review stage records a
  golden event sequence (approval, approval held at autonomy level 1,
  rework) and writes no pin; an active copy of the built-in records the
  same events, messages and Glassroom events, and pins it.

Decisions made while building it: the delivery-identity prerequisite of
§5 guards a retry of a side-effecting step; this slice adds no retry, no
step rows and no step-level resumption (the loop's own resumption is
unchanged), so it ships without it, and step rows wait for it (ISO/IEC
20000-1 change management: no new failure mode without its control). A
refusal blocks rather than falls back (OWASP ASVS 4.0.3 V1.4, fail closed;
POSITIONING.md rule 6 for the digest). An unverified delivery under a pin
waits for a person rather than going back to work, since a rework does not
make an honest unverifiable claim verifiable (I7). Removing QA, listed under
slice 5, comes with this slice because `closed_on_evidence` and its history
rules are this slice's (§7.1). Two active versions for one kind are refused
at activation and blocked at run time rather than ordered (NIST SP 800-53
CM-3, one configuration in force).

Not in slice 3: step rows (`task_step_runs`), `sprint_workflow_runs` and
step-level resumption (with the delivery-identity prerequisite), bindings
and custom columns (slices 4 and 5), and everything `plan` names as later.

### 7.4 What slice 4 built

Issue #829. A company's custom columns are views over the six statuses;
nothing about how work is done changes, and no workflow is bound to a
column.

- **The table** (`models/workflow.py`, migration `0076_board_columns`):
  `board_columns`, one row per column with its `company_id`, the status it
  is a view of (fixed once created), its label and its position among the
  columns of that status; and `BacklogItem.board_column_id`, the custom
  column a card sits in, always one of its own status's (§5).
- **The rules** (`services/loop/board_columns.py`). The board shows the six
  statuses left to right, as before; each status's own column comes first,
  then its custom columns in order. A card sits in its status's own column
  unless placed in one of its custom columns. `place` moves a card between
  columns of one status through a conditional update on the status it has:
  no status change, no task event, no `updated_at`; a column of another
  status is a 409 `status_mismatch`. A move to another status is today's
  `PATCH /v1/backlog/{id}`, with its rules, and `tasks/task_events.record`
  clears a placement the new status does not match, whichever writer
  changed the row's status, so a card that comes back never reappears in a
  stale column. Removing a column returns its cards to their status's own
  column. Each change to a column is audited (`board_column_added`,
  `board_column_changed`, `board_column_removed`); a placement is a view
  and is not. At most 24 columns per company and 60 characters per label.
- **The routes** (`routers/board_columns.py`, §5): `GET` and `POST
  /v1/companies/{id}/board_columns` (a Viewer reads; a Manager adds),
  `PATCH` and `DELETE /v1/board_columns/{id}` (Manager) and `POST
  /v1/tasks/{id}/board_column` (Manager, as a Manager moves cards).
  `GET /v1/sprints/{id}/board` gains `board_columns` and `placements` only
  when the company has a column: with none, its answer is today's, byte for
  byte.
- **The board** (`components/KanbanBoard.tsx`, `lib/kanban.boardLanes` and
  `dropAction`): a custom column after its status's own, named by its label,
  with the status it is a view of in its title. A drop within one status
  only places the card; any other drop is the status move, then the
  placement once the status holds. Board → Columns
  (`components/board/ColumnsEditor.tsx`, the toolbar's Columns, a Manager's
  only) adds, renames, orders and removes columns; every refusal is the
  server's.
- **I11.** Task events, the history checker, dependencies, the inbox,
  sprint closing and the task worker read only `BacklogItem.status`; a test
  holds that no module under `services/` but `loop/board_columns.py` and
  the event writer names a column.

Decisions made while building it: a Manager edits columns, as §5 says, not
an Owner: a column is a view and changes nothing about how work is done,
while binding a workflow to one is an activation and the Owner's (§9
decision 2, slice 5) (ISO/IEC 27001:2022 A.5.15, least privilege for what
the action can change). A column's status is fixed, since moving it would
leave its cards in a column of another status; a column of another status is
another column. Columns order within their status and statuses keep their
order, so every lane still reads as its status. A placement is not audited:
it changes no record a decision rests on (ISO/IEC 20000-1 change management
covers the column, not the view). The number of columns and the label are
bounded (OWASP API Security Top 10 2023, API4).

Not in slice 4: refining a column with a saved view's filter (§3.5; a column
is its status, whole, until a binding needs more), ordering columns across
statuses, a custom label for a status's own column, and the rule that a
column a binding names cannot be removed (built with bindings, §7.5). The
keyboard move (Alt+←/→) and the card's status menu move between statuses
and land in the status's own column.

### 7.5 What slice 5 built so far

Issue #829. The first part of slice 5: bindings, budgets and the guards
that keep a binding honest. With nothing bound the engine resolves as in
slice 3, and the golden event sequences of §7.3 hold unchanged.

- **The table** (`models/workflow.py`, migration `0077_workflow_bindings`):
  `workflow_bindings`, one row per binding with its `company_id`, the point
  (`todo`), the custom column or none (the status's own column), the task
  kind or none (any), the workflow's name and `slot`, the binding point the
  backend computes, unique per company. `task_workflow_runs.binding_id`
  names the binding a pin resolved from.
- **The rules** (`services/loop/workflow_bindings.py`). A binding names a
  work workflow by name, so its version in force is the name's active one
  and a new version moves every binding of the name, for tasks started
  after it (§3.5). Only `todo` columns take one here; a `done` column or
  the sprint's close was a 409 `binding_point_later` until slice 8 (§7.11), and a
  column of another status a 409 `column_not_todo` (I11). A binding's kind
  must fit the workflow's `applies_to` (`binding_kind_mismatch`): a
  workflow for one kind binds only for that kind, and one for any kind
  never binds for QA's test-writing kind, whose built-in differs. A
  binding may precede the workflow's first activation and is not in force
  until then. Each binding and unbinding is a signed-in Owner's (§9
  decision 2, I4) and audited (`workflow_bound`, `workflow_unbound`).
- **Resolution** (`workflow_engine.resolve`, at the claim). Most specific
  first: the binding for the column the task was claimed from and its kind,
  then that column for any kind, then slice 3's rule over the active work
  versions no binding names, then the built-in. The claim records the
  custom column it took the card out of (`left_board_column_id`, written by
  `tasks/task_events.record` when a status change clears a placement), so
  the column read is the one at the claim, atomically. A binding made after
  a task's run started does not apply to that run, as a version activated
  after it does not (§9 decision 6).
- **The guards.** A column a binding names cannot be removed (409
  `column_bound`); a workflow a binding names cannot be deactivated (409
  `workflow_bound`), Flow's "no retiring a definition that is still
  bound"; a version whose kind no longer fits a binding of its name is not
  activated (`binding_kind_mismatch`). A bound name takes no part in
  `kind_taken`, and unbinding the last binding of a name whose active
  version would then apply by kind where another unbound version already
  does is a 409 `kind_taken`: one configuration in force per kind.
- **Budgets** (`workflow_engine.budget`). A pinned definition's
  `limits.rework` and `limits.review_failures` replace the company's rework
  budget and the three unusable reviews for that task, read by
  `qa_review.rework_limit` (the delivery gate, the quality gate, QA) and
  the review stage; the validator holds each within the ceiling of 5 (I7)
  and the engine applies them only while the pin's graph hashes to its
  sha256. Rework is counted in one shared budget, as today;
  `rework_counting: "per_source"` is still refused by the engine.
- **The routes** (`routers/workflows.py`): `GET` and `POST
  /v1/companies/{id}/workflow_bindings` (a Viewer reads; a signed-in Owner
  binds; an API token is refused like a Manager) and `DELETE
  /v1/workflow_bindings/{id}` (Owner). `GET /v1/companies/{id}/workflows`
  says `bindings_read` and lists them.
- **Readers.** Company → Workflows gains a Bindings panel
  (`pages/workflows/WorkflowBindings.tsx`): each binding with whether it is
  in force, and the Owner's bind and unbind. The task page's Workflow panel
  says which column's binding a task not started will run, and shows the
  budgets from the pin.
- **I11.** Loop code still reads only `BacklogItem.status`; the binding
  resolution is the one reader of a column, at the claim, and the test of
  slice 4 names it.

Decisions made while building it: a binding names a workflow, not a
version, so activation stays the one act that changes what runs and every
run still pins its version (NIST SP 800-53 CM-3, configuration change
control); one binding per point is a unique key over a slot the backend
computes rather than two partial indexes, so a NULL column and a NULL kind
both count and it holds on every database the tests use (ISO/IEC
27001:2022 A.8.32); a binding before the first activation is allowed and not
in force, so an Owner can confine a second workflow for a kind to a column
before it ever applies company-wide (NIST SP 800-53 CM-3, one configuration
in force; ISO/IEC 20000-1 change management); the column a task runs under
is the one the claim records, never the card's placement read later
(OWASP ASVS 4.0.3 V1.4: decide on the authoritative record); budgets are
read from the pin and only while its digest holds, and a mismatch is left
to the stage's own check, which blocks for a person (fail closed).

Left by this part for the next pull request of slice 5: a second `review`
and the rule that no role reviews its own work across two reviews, `approve`
as a step the engine runs with `person_only` or a subset of the Manager
policy's accept rules applied as the intersection with the current policy
(I9), `notify` through the webhook outbox, and `rework_counting:
"per_source"`. The first two are built (§7.6), the last two in §7.7.
Also not here: bindings for `done` columns and the sprint's close (slice 8)
and refining a column with a saved view's filter (§3.5).

### 7.6 What the second part of slice 5 built

Issue #829. The review stage: reviews by several roles in sequence, and an
`approve` step the engine runs. Removing QA's review was built with slice 3
(§7.3). With nothing bound or active, or a pinned definition with one review
by QA, the review stage records the golden event sequences of §7.3
unchanged.

- **What the engine runs** (`contracts/workflow_plan`). A work definition
  may name more than one `review`, one after another, each by any catalogue
  role (`config.role`); `plan` returns them in order (`reviews`). Reviews
  side by side stay refused (`engine_order`, slice 7, built in §7.10), and a second step of
  any other type stays refused (`engine_step_count`, which no slice plans).
  The `approve` step runs with any `when` (`guard` or `always`) and
  `approver` the validator allows; `plan` returns them (`approve`).
- **The validator** (`contracts/workflow_validation`). Two reviews by one
  role are refused (`review_role_duplicate`): the same role reading the same
  work twice is one review. An `approver` other than `person_only` or a
  non-empty subset of the two accept rules was already refused
  (`config_invalid`, I9).
- **Reviews in sequence** (`worker/review_steps`, called by
  `worker/workflow_stage.next_review` before the review). Each step's
  reviewer is its role, except that a role never reviews its own work: a
  step whose role is the task's assignee goes to the Architect when the
  company hired one, as today's QA review does. With two reviews or more the
  rule is strict at run time: a reviewer who is still the assignee, or two
  steps that come to one role, block the task for a person (`blocked` with
  `needs_person`, reason `workflow review_role`), never one review counted
  twice. The next review is the first whose reviewer has not approved the
  current delivery (its `reviewed` events since the latest `delivered`). An
  approval before the last is a `reviewed` event naming its
  `workflow_step`, with no status change: the task stays `in_review` for the
  next reviewer, and no hold is read. Only the last review's approval meets
  the hold check and the terminal guard, so no review closes alone. Any
  review's `NEEDS WORK:` is today's send-back, from the one shared rework
  budget; the next delivery is read by every review again. The unusable
  answers are counted per task across its reviews, as today.
- **The approve step** (`workflow_engine.approve_of`). With `when: always`,
  `worker/review_hold.person_hold` holds every approval (and, without a
  review, every verified delivery) for acceptance, with the step named in
  the hold. Such a hold is not the autonomy level's, so the Manager agent
  may accept it only under the strict rule `accept_high_risk`, as the
  history checker already requires. Its `approver` narrows who may accept:
  the Manager agent's inbox reads it for a held task
  (`sprint_control.workflow_approvers`, the loop's public reader, into the
  fact `workflow_approvers`), and `management/manager_rules.rule_holds`
  lets an accept rule hold only when the step names it too; `person_only`
  names none. The policy's own rules are weighed first, so a rule the
  company's policy does not name never holds whatever the step names: only
  the intersection applies (I9). A pin whose graph no longer hashes to its
  sha256 reads as `person_only` and `always`.
- **Readers.** The task page's Workflow panel shows each review's own
  verdict, the next one running and the guard waiting until every review
  approved, and, for an `approve` step, who may accept and whether it asks
  every time. Glassroom says when a review approved and the next follows
  (`glassroom.events.review_step_approved`).

Decisions made while building it: a second review must be another role's,
at save and at run time, after the separation of duties of NIST SP 800-53
AC-5; with one review a self-review keeps today's rule (the Architect if
hired, else the reviewer itself), so a definition with QA's review alone
runs today's loop. The narrowing is applied where the Manager agent
decides, from facts read at decision time, not stored with the suggestion
(NIST SP 800-53 AC-6, least privilege; OWASP ASVS 4.0.3 V1.4, fail
closed). An intermediate approval records no hold and no status, so a task
never waits for a person before every reviewer read it, and the history
checker's rules hold unchanged; it gains no rule here (`history_check.py`
is protected), and a stricter one (`done` only after every review of a
pinned graph) is left to the owner (built in §7.7, with the owner's merge).

Left by this part, and built by the next (§7.7): `notify` through the
webhook outbox, `rework_counting: "per_source"`, and the history checker's
rule for several reviews.

### 7.7 What the third part of slice 5 built

Issue #829. The last of slice 5: `notify` steps, rework counted per source,
and the history checker's rule for several reviews. With nothing bound or
active, or a pinned definition with neither `notify` nor a budget per source,
the review stage records the golden event sequences of §7.3 unchanged.

- **What the engine runs** (`contracts/workflow_plan`). A work definition
  may name `notify` steps (`plan` returns each with the stage steps it
  follows, transitively, as `notify`) and `limits.rework_counting:
  "per_source"` (`rework_counting`). A notify step is outside the stage
  order: it never blocks, never settles a task and nothing waits for it
  (§3.4), so a step whose `after` names one is refused
  (`engine_after_notify`, which no slice plans), and so is a notify after
  the `approve` step (`engine_notify_after_close`, slice 8): the approve
  step finishes only when the task closes, which is the after-done
  workflow's, and the webhook's `task_done` already says it. A step type the
  work lifecycle does not run is `engine_step_type`, which no slice plans.
- **Notify** (`worker/workflow_notify`). A notify step fires once per
  attempt (the events since the task's last `claimed`) at the first point
  the review stage passes after every step it follows finished: the
  delivery passed the delivery gate (`produce`, `run_tests`, `verify`;
  `workflow_stage.next_review` calls `fire` before any review or the guard),
  or a review's reviewer approved the current delivery (`review` calls
  `fire` after each review). It records a `notified` task event (actor
  `system`, the pin, the step, the steps it follows): no text, no comment,
  no status, no flag, an advice kind that never changes what the board
  answers. A notify that cannot be recorded is logged and dropped; it never
  stops the stage.
- **The delivery** (`integrations/webhooks`). The loop may not import
  `integrations`; the webhook's own `before_flush` watcher sees the new
  `notified` event and queues a `workflow_notify` delivery in the same
  transaction (so a rolled-back event sends nothing) whenever the company's
  webhook is enabled, whatever events it asked for: the Owner's activation
  of the workflow is the subscription. The body names the task, the
  workflow's pin and the step, from the record; the outbox posts it signed
  and retries a failure with backoff, as every delivery. A failure, or no
  webhook, never reaches the task: the delivery is a record, not evidence.
- **Rework per source** (`workflow_engine.reworks`, `record_for`). Under
  `"per_source"` each source spends its own budget of `limits.rework`: the
  text gate (`worker/quality_gate`), the delivery gate
  (`worker/delivery_send_back`, moved out of `worker/review`, which is at
  its 600-line limit) and each reviewer by name (`worker/review` hands QA a
  record whose `reworks` is that reviewer's), each counting its own
  `NEEDS WORK:` since a person's send-back
  (`tasks/task_projection.rework_requests_by_from_events`, or the thread's `board.rework_requests_by`), as before issue #766. A
  task still settles: at most the budget times the number of sources, each
  budget within the ceiling of 5 (I7). One shared budget, or a built-in,
  counts every cause, as today. The task page's Workflow panel shows how
  rework is counted and, per source, what each spent.
- **The history checker** (`history_check.py`, I6; a protected path that
  lands with the owner's merge). `done_before_every_review`: under a pinned
  graph of several reviews (the pin in force at the close, by its
  `start_event_id`), a close to `done` other than by a person follows as many
  distinct reviewers' approvals since the last `delivered` as the graph has
  reviews; one reviewer approving twice is one review. And a close is no
  longer dated at an approval before the last: an approval whose event names
  its `workflow_step` closes nothing when `worked_before_dependency` reads a
  dependency's close, so a two-review task closes at its last approval.
- **Readers.** The task page's Workflow panel shows a notify step done once
  its event is recorded, and the rework spent per source.

Decisions made while building it: the engine records an event and the
outbox's watcher delivers it, so the loop never imports `integrations` and
the outbox keeps its retries (ISO/IEC 27001:2022 A.8.32; the dependency
rule of ADR 0012); a notify step fires once per attempt at a point the
engine already passes, never on a schedule of its own, and never after the
close (Google SRE, alerting on symptoms the system observed; NIST SP 800-53
CM-3 for the after-done point that slice 8 configures); the webhook's event
filter is the Manager's choice of the built-in events, and an Owner-activated
notify step is delivered whenever the webhook is on, since its activation
already is the Owner's subscription (NIST SP 800-53 AC-6: the stronger
role's explicit act); reviewers are counted per source by the name they sign
with, the key the thread and the events share (issue #766's earlier rule);
the history checker counts distinct approving actors rather than restating
the run-time substitution of a self-review, which can only make two steps
one role and is refused at run time (NIST SP 800-53 AC-5); a person's close
is exempt, as every rule of the checker leaves a person's decision to her.

Not in slice 5: a notify step after the close (slice 8, with after-done
workflows), notify steps of sprint workflows (slice 8), notify steps side
by side with reviews in parallel branches (slice 7, §7.10), and a delivery record
read back on the task page (the outbox row is the company webhook's, shown
on its settings).

### 7.8 What the first part of slice 6 built

Issue #829. Each work version is measured by the board's numbers and
reverted when clearly worse (§3.6). The ScrumMaster's proposals are the next
pull request. Nothing changes how a task runs: a revert changes which
version is active, which the engine already reads at each claim.

- **The columns** (`models/workflow.py`, migration
  `0078_workflow_measurement`): `workflow_definitions` gains `replaced_id`,
  `baseline`, `measurement`, `result` and `measured_at`; `status` may be
  `reverted`. Nullable only: a version activated before is never measured.
- **The baseline** (`services/loop/workflow_measure.baseline_for`, at
  `workflow_definitions.activate`). The last two completed sprints, fixed by
  id, and their numbers over the tasks the version would have run (its
  kind's, or every kind but QA's test-writing one), with the active
  version the activation retired (`replaced_id`). Activating a version
  again, by hand, measures it again.
- **The measurement** (`workflow_measure.measure`). The tasks pinned to the
  version (`task_workflow_runs`) in the first two completed sprints after
  activation: rework requests per task, the blocked share (a task waiting
  for a person to accept a high-risk delivery is not a failure, as for
  procedures) and the first-attempt share (done with no rework request and
  no person's send-back, as the routing record counts it). All read from
  the task record the platform keeps; no agent's report is read. While the
  window is open the numbers so far are stored, with no result.
- **The verdict** (`workflow_measure.judge`, pure). §3.6's rule:
  `reverted` when rework per task rises by more than 0.25, the blocked share
  by more than 0.10 or the first-attempt share falls by more than 0.10
  (limits compared at the numbers' own precision, so a share exactly at the
  tolerance is within it); else `kept`. `unmeasured` when either side has
  fewer than **10** tasks: at ten, one task moves a share by exactly the
  tolerance and never past it. The rework and blocked tolerances and the
  windows are read from `learning/procedures`, so a procedure and a version
  are judged alike; the first-attempt tolerance lives in `workflow_measure`.
- **The revert** (`services/loop/workflow_revert.py`, at each close, from
  `worker/procedures_round` before the procedures). A clearly worse version
  becomes `reverted` and the version it replaced is active again
  (`workflow_definitions.revert`, conditional updates in one transaction,
  audited `workflow_reverted` by `platform:workflows`), only when that
  version is the retired one this activation retired, an Owner had
  activated it, its digest holds, the validator and the engine accept it,
  it fits the name's bindings and no other unbound version holds its kind.
  A version that replaced the built-in is retired and the built-in applies
  again, unless a binding names it. Otherwise it stays in force as
  `flagged`, with the reason named. The restored version is `restored` and
  not measured again. Tasks pinned to the reverted version keep it until
  they settle (§9 decision 6). `kept`, `unmeasured` and `flagged` are
  audited `workflow_measured`.
- **Who is told.** The Owners get a `workflow_reverted` or
  `workflow_flagged` personal notice, and the team a ScrumMaster message
  with the numbers. Company → Workflows shows each version's baseline beside
  its pinned tasks' numbers, the result and its reasons, and the `reverted`
  status; an Owner may activate a reverted version again.

Decisions made while building it: the baseline is the tasks the version
would have run, not the whole board, since a version for one kind compared
with every kind's numbers would be judged on another population (§8;
ISO/IEC 25010 measurement validity). The minimum sample of ten tasks a side
keeps one unlucky task from reverting an Owner's version, as the procedures'
tolerances intend (Google SRE, alerting on sustained symptoms rather than a
single event). A revert that cannot restore a version the backend vouches
for flags instead of switching, and never falls back to something no Owner
activated (OWASP ASVS 4.0.3 V1.4, fail closed; ISO/IEC 27001:2022 A.8.32,
change management). An Owner may activate a reverted version again: the
numbers decide by default, a recorded human decision may overrule them
(NIST SP 800-53 CM-3).

Not in this part: the ScrumMaster's proposals (a draft in a fixed format at
the retrospective, the proposer recorded, a draft whose sha256 matches a
reverted or rejected version dropped; only an Owner activates) and the
retrospective request showing the versions' numbers (both built in §7.9), a
line in the Manager brief, and the sprint workflow's measurement on its integration outcomes
(slice 8). The open question of §10 stays open: a procedure measured in a
sprint where a workflow version also changed is still measured as before.

### 7.9 What the second part of slice 6 built

Issue #829. The ScrumMaster's proposals (§3.6). Nothing changes how a task
runs, and nothing the ScrumMaster writes is put in force by the platform.

- **The columns** (`models/workflow.py`, migration
  `0079_workflow_proposals`): `workflow_definitions` gains `proposed_by`,
  `proposal_claim` (the agent's reason, a claim) and `proposal_evidence` (the
  sprint, the version revised, the digest and the retrospective's numbers the
  platform computed, an observation). A claim and an observation never share
  a column. Nullable only: every earlier draft reads as a person's.
- **The request** (`services/loop/workflow_proposals.request_section`). The
  procedures round's one question to the ScrumMaster, after a sprint with
  rework or blocked tasks (`worker/procedures_round`), adds the work versions
  in force with their graphs and measured numbers (§7.8), or the built-in
  when none is, the last versions reverted or rejected, how many proposals
  wait, and the format: a `WORKFLOW` line, the definition as one JSON object,
  `WHY:` and `END`.
- **The checks** (`workflow_proposals.propose`, after the company standards
  round). One block per retrospective. A block is dropped, with its reason
  named, audited `workflow_proposal_dropped` and told to the team, when it is
  not one JSON object (`not_json`), the row cannot hold it or its name is a
  built-in's (slice 2's reasons), it is not a work workflow
  (`lifecycle_later`, slice 8), the validator refuses it
  (`workflow_invalid`), the engine cannot run it (`engine_unsupported`), its
  steps are those of a version the company already has (`already_decided`:
  reverted or rejected, or a draft that waits, the version in force, or a
  retired version an Owner may activate again), or three proposals already
  wait for an Owner (`too_many_open`). Unlike a person's draft, an agent's
  draft that no Owner could activate is not stored.
- **The draft** (`workflow_definitions.draft` with `proposal`). A revision of
  its name's latest version, or a first version, created by and proposed by
  `agent:ScrumMaster`, with the backend's version and sha256 as for any
  draft; audited `workflow_proposed` under the agent's name. The Owners get a
  `workflow_proposed` notice in their inbox, linking to Company → Workflows,
  which shows the proposer, the reason labelled as the agent's claim and,
  apart from it, the sprint and its numbers.
- **Activation.** Unchanged: a signed-in Owner's, with every check of §7.2,
  §7.3 and §7.5, at every autonomy level; `change_workflow` stays in
  `ALWAYS_ESCALATE`, and the procedures' autonomy-level adoption does not
  apply. An activated proposal is measured and may revert like any version.

Decisions made while building it: the digest that drops a repeated proposal
excludes the name and the version, since the backend sets the version and a
rename changes no step (POSITIONING.md: deterministic comparison, computed by
the backend; NIST SP 800-53 CM-3, a decided change is not reopened by a
rename). An agent's draft must pass the validator and the engine before it is
stored, so the Owner's inbox holds only versions an Owner could activate
(OWASP ASVS 4.0.3 V1.4, fail closed on untrusted input; the agent's answer
is untrusted input). Three open proposals per company and one per
retrospective bound what the agent can put in front of the Owner (OWASP API
Security Top 10 2023, API4, unrestricted resource consumption). Only a work
workflow is proposable, the one lifecycle the engine runs and the numbers
measure (ISO/IEC 25010 measurement validity).

Not in this part: a line in the Manager brief, a Manager agent inbox item
(the agent may not act on `change_workflow`, so the Owners' notice is the
inbox), and proposals for after-done and sprint workflows (slice 8).

### 7.10 What slice 7 built

Issue #829. Reviews side by side: a fan-out over the current delivery, then
a join the platform decides. With nothing bound or active, or a pinned
definition whose reviews follow one another, the review stage records the
golden event sequences of §7.3 unchanged.

- **What the engine runs** (`contracts/workflow_plan`). The reviews of one
  ready set are one `group` and run in parallel; each review in `reviews`
  names its group. Every step that becomes ready after a group must wait
  for each of its branches (`engine_join`, which no slice plans: a step
  after half a fan-out is no join), and only reviews share a ready set
  (`engine_order`, which no slice plans now). Two reviews by one role are
  refused at save (`review_role_duplicate`, §7.6), side by side as in
  sequence. A `notify` step may follow one branch, several or all
  (`workflow_notify` reads each branch's approval as a step finished).
- **The fan-out** (`worker/review_branches`, called by `worker/review`
  when `review_steps.next_step` names `branches`). Every branch of the group
  whose reviewer has not approved the current delivery is its own review
  session: its reviewer, prompt and model call. The calls run concurrently,
  at most `PARALLEL_REVIEWS` (3) at once; the review cycle reviews one task
  at a time, so the bound holds for the worker. Nothing is written while
  they run: every write follows, in the group's order, in the cycle's
  session. An answer that is not a verdict is a failed review of that
  branch (`review_failed`), counted against the task's review failures as
  today.
- **Each verdict recorded.** A branch's verdict is a `reviewed` event by its
  reviewer naming its `workflow_step` and `workflow_group`, with no status
  change, and its message to the assignee: the reviewer's claim, kept with
  the step that asked for it.
- **The join**, the platform's, from those records and never from an
  agent's summary. Any `NEEDS WORK:` decides at once, whatever the other
  branches say or whether they answered: today's send-back
  (`qa_review._decide`, extracted from `_qa_review`), decided and committed
  first, the other branches' verdicts recorded after it, so a task never
  stays in review with a `NEEDS WORK:` it did not act on. The rework is
  counted as in §7.7: under one shared budget each `NEEDS WORK:` of the
  round is a rework request and counts; per source, the asking reviewer's
  own budget, and a branch whose budget is spent decides, so a spent budget
  always blocks. When every branch of the group approved the current
  delivery (read back from the task's events, so a branch that approved in
  an earlier cycle counts), the next group or review follows; at the last,
  the last branch's approval meets the hold check and the terminal guard,
  and its `reviewed` event names the join (`workflow_join`: the group and
  each branch's recorded verdict). A failed branch leaves the join open,
  and the next cycle runs only the branches still to answer.
- **No role reviews its own work.** At save, two reviews by one role are
  refused; at run time a reviewer that is the assignee, or two branches that
  come to one role, block the task for a person before any branch runs
  (`review_role`, §7.6).
- **The history checker** (`history_check.py` with its workflow rules moved
  to `history_check_workflows.py`, I6; a protected path that lands with the
  owner's merge). `done_before_every_review` holds side by side as in
  sequence: a branch's approval names its `workflow_step` and never dates a
  close, and the join's close follows as many distinct reviewers' approvals
  as the graph has reviews. A new rule, `done_over_needs_work`: under a
  pinned graph of several reviews, no close to `done` other than by a person
  after any review's `NEEDS WORK:` on the current delivery.
- **Readers.** The task page's Workflow panel shows each branch's own
  verdict and reviewer and, on each, the reviews it runs side by side with;
  each review waits only for the reviews of the ready sets before its own.
  Glassroom says when a branch approved and the join waits for the others
  (`glassroom.events.review_branch_approved`).

Decisions made while building it: the join reads the recorded verdicts, so
a branch's answer counts once it is an event and the join survives a
worker restart (POSITIONING.md: the platform's record, not an agent's
claim; ISO/IEC 20000-1 change management for the restart). A send-back is
decided before the other verdicts are written, so a crash between the two
loses at most a reviewer's message, never the task's state (OWASP ASVS
4.0.3 V1.4, fail closed). Every `NEEDS WORK:` is a rework request and spends
a shared budget, as §3.6's rework per task counts requests; two branches
asking in one round spend two (I7: the task settles sooner, never later).
Concurrency is bounded per task and the cycle reviews one task at a time
(OWASP API Security Top 10 2023, API4, unrestricted resource consumption;
Google SRE, load shedding by a fixed bound). Only reviews run side by side,
since every other step writes to or decides about the worktree (§3.3,
Bernstein's conditions).

Not in slice 7: a refutation by a parallel `verify` (one `verify` runs, and
it precedes every review); cancelling the other branches' model calls once
one says `NEEDS WORK:` (each call is one turn, already bounded); and a step
other than a review or a notify side by side (no slice plans it).

### 7.11 What slice 8 built

Issue #829. After-done and sprint workflows, configured. With nothing bound
to the `done` point or the sprint's close, nothing is written and the close
runs today's integration and draft request through today's code; the work
loop is untouched, and the golden event sequences of §7.3 hold unchanged.

- **What the engine runs** (`contracts/workflow_release_plan`, reached from
  `workflow_plan.plan` for these lifecycles). After done: `publish` (once)
  and `notify`. At the sprint's close: `integrate` (once, required),
  `publish` (once, after it) and `notify`. Each step in the order it becomes
  ready, run once every step it waits for finished, whatever that step's
  outcome. No step waits for a notify (`engine_after_notify`); a second
  publish or integrate is `engine_step_count`; another type
  `engine_step_type`. `POST .../validate` and activation read it, so a
  version the engine cannot run is a 409 `engine_unsupported`, as for work.
  The built-in sprint close is written out as it runs today: `integrate`,
  then `publish`.
- **Bindings** (`workflow_bindings`). The `done` point takes an after-done
  workflow, for a kind or any, and `sprint_close` a sprint workflow, for no
  column and no kind; each only of its lifecycle (`lifecycle_mismatch`).
  A task closing `done` lands in the Done status's own column, so a custom
  `done` column is `column_not_landing`: a move between columns of one
  status runs nothing (I11). Only a binding puts these in force: an unbound
  `done` point runs nothing, as §3.5 says, and an unbound close runs the
  built-in. Binding stays a signed-in Owner's (I4); a bound name is not
  deactivated (`workflow_bound`).
- **The run** (`loop/workflow_release`, the table `release_workflow_runs`,
  migration `0082_release_workflow_runs`, apart from `task_workflow_runs`,
  which the history checker and the measurement read as the version a task
  worked under). It pins the definition's id, name, version, graph and the
  backend's sha256 with the binding and what started it (`trigger`, unique:
  two replicas never start one run twice). An after-done run starts at the
  `done` event of a task that closed after the binding and the activation
  and still stands on it (§9 decision 6); a sprint run on the integration
  job written at the close (§3.5: a sprint workflow pins its version at
  close). Before every step the pin is checked again (`workflow_engine.check`);
  a mismatch ends the run `refused`, audited `workflow_refused`, never
  half-run. A sprint run refused at the close leaves the integration
  `error` for a person, who integrates by hand: the engine never falls back
  to the built-in for a version an Owner bound.
- **The steps** (`release/workflow_runs`, reaching the loop through
  `sprint_control`). `integrate` finishes when the latest integration since
  the run's job settled, with its status; `publish` at the close is today's
  draft request (`auto_publish`: only a passed suite, under the forge
  policy), and after done the task's latest run as a draft request
  (`git_publish`): only when its latest Verification is `verified`, under
  the forge policy, never a commit already published (read back first);
  `notify` is recorded on the run with the outcomes of the steps it follows,
  and the webhook's watcher queues a `workflow_notify` delivery in the same
  transaction. Each outcome is the platform's record (the integration row,
  the `RunPublication`, the delivery), kept on the run; none moves a task.
  A replica advances a run under a lease (a conditional update); a sweep
  every 30 seconds pins the after-done runs due and advances every run whose
  lease lapsed; a daemon that does not answer leaves a step pending, an
  infrastructure retry that is never counted (§3.4).
- **Readers.** `GET /v1/sprints/{id}/workflow` (Viewer): the sprint workflow
  that applies at the close and the sprint's runs, shown on the sprint page
  (`components/ReleaseRuns.tsx`); the task page's Workflow panel gains an
  After done section; Company → Workflows binds at the three points.

Decisions made while building it: there is no local-merge step after done.
A merge into the base branch is a release under the separation of duties
(`platform/sod`: whoever started the sprint does not merge its work), and an
automatic step activated by an Owner would bypass that check (NIST SP 800-53
AC-5; ISO/IEC 27001:2022 A.5.3). A `done` binding names the status's own
column, where a close lands, rather than a custom column, since a placement
is a view and records no event (I11). Runs live in their own table, so the
history checker's and the measurement's reading of `task_workflow_runs` is
unchanged (ISO/IEC 20000-1 change management: no new failure mode in a
protected reader). The sprint workflow pins at the job written at the close
and a refusal leaves the integration to a person rather than running the
built-in (OWASP ASVS 4.0.3 V1.4, fail closed). After-done publication
requires a `verified` latest Verification even though the task is `done`,
since a person may close a task by hand on an unverified run, and a draft
request's description is the run's evidence (I10). Each step finishes on
the platform's record and never on an agent's account (POSITIONING.md).
Outcomes are scheduling state on the run, not a second chain: the records
they name are the evidence (Google SRE, a single source of truth for state).

Not in slice 8, left for later: measuring a sprint workflow on its
integration outcomes and reverting it (§3.6, §7.8), the ScrumMaster's
proposals for after-done and sprint workflows (still `lifecycle_later`,
§7.9), a landing column a `todo` binding names for its tasks' close (§5),
and `task_step_runs` for work steps (with the delivery-identity
prerequisite). A notify after the work workflow's `approve` step stays
refused (`engine_notify_after_close`): bind an after-done workflow with a
notify step instead.

### 7.12 What slice 9 built

Issue #829. The console producer as a `produce` step. With nothing bound or
active, or a pinned definition whose `produce` step says `producer: llm`,
the task is produced as today, byte for byte, and the golden event
sequences of §7.3 hold unchanged.

- **What the engine runs** (`contracts/workflow_plan`). A work definition's
  `produce` step may say `producer: console`; `plan` no longer refuses it
  and answers the step's `producer`. `llm`, the built-ins' and every earlier
  version's value, keeps today's meaning: the task worker's producer, which
  is the console producer the company named for the role in Settings →
  Console producers when one can run, and the model otherwise. `console`
  requires the console producer. The CLI is still the one the company names
  for the role, with its sandbox, `console_env` and cooldowns
  ([producers](contexts/producers.md)); a workflow names no CLI.
- **The run** (`worker/workflow_produce`, read by `worker/task_run._produce`
  before the Architect's brief, so a refused pin costs no model call). The
  pin is checked before use (`workflow_engine.running`); one that no longer
  checks out blocks the task for a person, as at every other stage. Under
  `console`, `console_host.produce_required` calls the producer with
  `required=True`, which never hands the task to the model: where the model
  would take it today and nothing ran (no CLI named for the role, a
  cooldown, no Git workflow or project, a sandbox other than `container` or
  `bwrap` with network on), it raises `ConsoleProducerUnavailable`, says so
  in the Glassroom (`producer_decision: unavailable`), and the task is
  blocked for a person (`blocked` with `needs_person` and `explicit_block`,
  payload reason `workflow console_unavailable`, audited
  `workflow_producer_unavailable`). The pin stays in force: the workflow
  can run once the CLI can, and a person moves the task back to To do. A
  quota stop or a missing CLI after the run started is recorded as a run
  that delivered nothing, with its cooldown, and blocks the task as any
  failed console run does today.
- **The evidence.** Unchanged and the point of the slice: whoever produces,
  `verify` follows (I1). The CLI's output is a claim kept in the
  deliverable's text; the files the daemon read back, with their sha256, are
  the observation, verified by the Verifier's `console_run` check, the
  tests, the standards, the risk tier and the reviews (I5). The run keeps
  the task worker's producer with `via: console:<cli>`, so every reader of
  the run, the history checker and the measurement read it as before.
- **Readers.** The task page's Workflow panel says, on the `produce` step,
  whether the model or a console producer produces it, or that a console
  producer is required and the model never takes its place.

Decisions made while building it: `producer: llm` keeps today's meaning
rather than forbidding a console producer, since every built-in and every
stored version already says `llm` and an Owner-activated version must run
as it ran when activated (ISO/IEC 20000-1 change management; §7.3's parity).
A required console producer that cannot run blocks for a person rather than
falling back to the model or waiting on a schedule: the Owner chose the
producer, and running another is the configuration change CM-3 reserves to
her (NIST SP 800-53 CM-3; OWASP ASVS 4.0.3 V1.4, fail closed); a cooldown
gives no time the platform could wait out without re-claiming the task on
every dispatch. The block keeps the pin, since the definition is sound and
only the producer is missing. Which CLI runs stays the company's setting,
which a Manager edits, so the workflow pins the requirement, not the
binary; the run's evidence names the CLI that ran (`via`).

Open for the Owner: whether `producer: llm` should, in a version that says
so, forbid a company's console producer (model only), and whether a
`produce` step may name its CLI (`cli`), pinning the binary with the
version. Neither is built: both change what a stored version runs, so
both wait for the Owner (§9). Also not here: ingested producers'
workflows (§9 decision 8, §10).

## 8. Risks, and what is not taken from Flow

**Risks:**

- Claims laundered through configuration. Mitigation: closed registry, no
  script step, I5.
- The guard drifting from the graph. Mitigation: the UI shows the guard's
  reason from the same function.
- Step rows and events disagreeing. Mitigation: one writer, cross-checked by
  the history checker.
- Numbers that cannot be compared across workflows. Mitigation: measure each
  version only over its pinned tasks.
- Removing QA. Mitigation: `verify`, the guard and the high-risk hold stay;
  the version is measured; the UI says no reviewer reads the work.
- Custom columns leaking into the loop. Mitigation: I11 and an import test.
- An automatic revert surprising the Owner. Mitigation: it returns only to
  a version the Owner activated, audited, and the brief and inbox say so.
- Slice 3 rewrites the most load-bearing file. Mitigation: no behaviour
  change, golden event sequences.
- Scope creep toward a general automation engine.

**Not taken from Flow:** Temporal; completion by the agent's own
`finish_session` (a claim); `skip` failure policies (a way around `verify`
or a hold); approvals with no approver stored; a person advancing every
step; a container, runtime or model per step (the environment and models
stay the company's); free-text instructions per step (procedures do that);
assets passed between steps; chat, webhook and scheduled triggers; an agent
that writes workflows.

## 9. Decisions

The owner answered on 2026-11-09. Calls marked *(best practice)* were made
for her where she asked for best practice.

1. **QA review is optional per workflow.** `verify` and the guard stay
   mandatory, and `run_tests` stays where delivery tests run. Without QA, a
   task closes on verified evidence plus the guard. (§3.1, I1, I10.)
2. **Activation is an Owner's action**, like `delete_sprint`. Binding is
   an activation too *(best practice)*. `change_workflow` joins
   `ALWAYS_ESCALATE`. (§5, I4.)
3. **Custom columns, yes**, each mapped to exactly one of the five
   statuses. (§3.5, I11.)
4. **Versions are measured and may revert** by the procedures' rule. The
   first-attempt tolerance of 0.10 is new *(best practice)*. The ScrumMaster
   may propose; only an Owner activates. (§3.6.)
5. **Retry budgets** default to rework 2 and unusable reviews 3, with a
   hard ceiling of 5. (§3.4, I7.) *Those were today's values on 2026-11-09;
   issue #766 then made rework one budget of 3 per task, and the defaults
   follow today's loop (§3.4).*
6. **New versions apply to tasks started after activation.** A task in
   progress keeps its pinned version. (§3.5.)
7. **Integration is a separate sprint workflow**: `integrate`, then
   optionally `publish` and `notify`. Its default is today's
   integration. (§3.1, §3.5.)
8. **External producers are future work.** Their runs keep today's path:
   the Verifier, then a person's decision, with the Reviewer agent's
   suggestion and the Manager agent under its policy.
9. **A step may narrow the Manager policy, never widen it.** (§3.2, I9.)

## 10. Open questions

- Whether a procedure measured in a sprint where the workflow also changed
  is marked `unmeasured`. To confirm when slice 6 is built.
- Workflows for runs ingested from other producers (decision 8).
