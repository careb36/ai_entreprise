# The loop context

Driving a sprint's tasks: the task worker, board moves, carry-over, sprint
control, a person's review of a run and the company bootstrap. It decides what
happens next from the evidence; it never computes a verdict itself. Read this
before changing `backend/app/services/loop/`; each module's docstring has the
detail.

- **Folder:** `backend/app/services/loop/`
- **May import:** [contracts](contracts.md), [platform](platform.md), [tasks](tasks.md), [models](models.md), [evidence](evidence.md), [workspace](workspace.md), [tools](tools.md), [learning](learning.md), [planning](planning.md), [producers](producers.md). Imported by [release](release.md) and [management](management.md).
- **Interface:** `carry_over`, `delivery_checks`, `run_review`, `sod_requesters`, `sprint_control`.
- **Modules:** `acknowledgement_expiry`, `agent_config_history`, `answers`, `board_columns`, `board_moves`, `branch_overlap`, `carry_over`, `changelog_observe`, `company_service`, `company_standards_delivery`, `console_host`, `daemon_gate`, `delivery_autofix`, `delivery_checks`, `delivery_faults`, `delivery_static`, `delivery_suites`, `docs_checks`, `edit_plan`, `folder_baseline`, `foundation_setup`, `in_flight`, `live_state`, `platform_hold`, `preconditions`, `refuted_undo`, `repeat_delivery`, `replicas`, `review_digest`, `routine_revisions`, `routines`, `run_review`, `run_window_gate`, `sod_requesters`, `sprint_archive`, `sprint_budget`, `sprint_close`, `sprint_control`, `task_branch_resolution`, `task_edit`, `task_routing`, `task_worker`, `wiki_close`, `worker/architect_brief`, `worker/board_record`, `worker/board_writes`, `worker/changelog_prompt`, `worker/close`, `worker/close_listing`, `worker/cycle_guard`, `worker/deliver`, `worker/delivery_comment`, `worker/delivery_send_back`, `worker/execute`, `worker/execute_tools`, `worker/intake`, `worker/messages`, `worker/procedures_round`, `worker/project_instructions`, `worker/prompt`, `worker/prompt_budget`, `worker/qa_review`, `worker/qa_review_announce`, `worker/qa_review_reads`, `worker/quality_gate`, `worker/record`, `worker/related`, `worker/resolver_round`, `worker/review`, `worker/review_branches`, `worker/review_evidence`, `worker/review_hold`, `worker/review_prompt`, `worker/review_steps`, `worker/scope_review`, `worker/sprint_notes`, `worker/standards_round`, `worker/task_run`, `worker/today`, `worker/triage_reads`, `worker/wiki_section`, `worker/workflow_notify`, `worker/workflow_produce`, `worker/workflow_stage`, `workflow_bindings`, `workflow_definitions`, `workflow_engine`, `workflow_measure`, `workflow_proposals`, `workflow_release`, `workflow_revert`, `workflow_view`.

## How it works

`task_worker.py` is the `task.assign` consumer the lifespan starts; it
re-exports the stages in `worker/`. `worker/intake` claims a task under its
lock; `worker/task_run` gathers context, `worker/execute` prepares the task's
worktree under the Git workflow (`developer_tools.enter_task_worktree`, so a
first attempt's tools run there) and calls the model,
`worker/deliver` sends the files to the daemon and `worker/record` ingests the
run and has the Verifier judge it. The run's claims keep the metrics the
answer states (`claimed-metric:` lines, `contracts/program_metrics.parse_claims`)
under `metrics`, apart from the metrics a declared program printed, which are
observations on the tool calls (`evidence/metric_matches`). `worker/review` runs the review cycle (one
replica at a time) that sends delivered tasks to QA; the delivery gate also
runs at handoff (`worker/review.gate_delivered`), so a delivery the evidence
refuted goes back at once and never waits in `in_review`, even while its
sprint is paused. Tests lost to a whole-file rewrite of a test file the task
did not ask to remove (`delivery_gate.TESTS_LOST`, issue #782) go back this
way too, with the lost test names, instead of waiting for a person.
`worker/close`
finalises a sprint once its tasks settle. The step-by-step flow is
[the sprint loop](../SPRINT_LOOP.md).

## Rules

- The verdict is the Verifier's. A review, an agent message or a sprint note is
  a claim, never evidence; a note's observations go in a separate `observed`
  field.
- A cut model answer is sent back, never recorded.
- A halted sprint (`planned`, `paused`, `cancelled`) dispatches, reviews and
  retries nothing.
- Work starts only when its preconditions hold: the company has a project
  folder (issue #966), and with delivery tests off or the host sandbox an Owner
  has recorded an acknowledgement. Every endpoint that starts work answers 409
  with `missing_project_folder` and `missing_acknowledgements` before changing
  anything; the Manager agent never stands in for the Owner; the worker checks
  again before it claims a task.
- Segregation of duties: a person who started a task's sprint, or sent the
  intake request it came from or that repeats it (issue #871), cannot accept
  its held delivery, from the web, a chat button or the board alike (403,
  audited `sod_refused`).
- A company that hosts the factory (`protected_paths_enabled`) never gets a
  model-planned follow-up sprint, whatever the setting.
- A sprint with evidence is archived, never deleted; the audit chain is never
  touched.
- What a sprint does once (follow-up, retrospective, procedures, engram)
  happens only at its first close.

## Components

### Reviews of a run

`run_review.py`: reviews as on a pull request, line comments and a review
(`comment`, `approve`, `request_changes`). A Manager writes them, a Viewer
reads them; audited `run_review_<event>` with `via` (`web`, `slack`, `teams`).
A review carries the comments still open: not resolved here, nor resolved on
the forge they were brought from (`external_resolved`, issue #920); an
outdated one is named at the line and commit it was written on, and a bot's
as the bot's ([release](release.md)).
On a task-worker run a review acts only where the loop waits for a person
(`request_changes` sends the task back with a `NEEDS WORK:` comment, `approve`
accepts a risk hold); anything else is a 409. On another producer's run it
records an approval. `sod_requesters.py` reads who asked for the work from the
records, for the segregation check: the sprint's starter, and the senders of
the intake requests its tasks came from (issue #871; a specification's
request sender is not a conflict, since approving it validates it against
the request) ([design](../archive/design/SEGREGATION_OF_DUTIES.md)).
From the web, the approval of a held delivery may carry an emergency reason
(issue #831); a chat button or a board move never declares one.
The integration's review is in [release](release.md#a-persons-review-of-the-integration).

### The company bootstrap and its foundation sprint

`company_service.py`, `foundation_setup.py`: `POST /v1/init_company` creates the
company, its agents and credentials, and plans "Sprint 0 — Foundations" unless
it is declined, or the daemon observed the folder to be a repository with
source code. The decision rests on the daemon's observation, never on a claim
in the request; an unobserved folder gets the sprint. The company, the Owner's
forge policy and the folder's sync record are one transaction, so a repeat
under one `Idempotency-Key` creates nothing
([platform](platform.md#a-repeated-creation-idempotency-key)).

### An agent's configuration and its revisions

`agent_config_history.py`: every change to an agent's name, role, persona,
seniority, specialty, model, system prompt or budget (`PATCH /v1/agents/{id}`,
Manager) is a revision: an `agent_config_changed` audit row, in the company's
hash chain, with the fields changed, their values before and after, who
changed them, the reason when given, and its source (`edit` or `rollback`).
`GET /v1/agents/{id}/config-revisions` (Viewer) lists them, newest first.
`POST /v1/agents/{id}/config-revisions/{revision_id}/rollback` (Manager) puts
back what a revision replaced, as a revision of its own with
`rolled_back_from`, and says which of those fields changed again since. A
rollback whose values the agent already has is refused (409). From
Paperclip's agent configuration revisions (MIT).

### A sprint's budget in money

`sprint_budget.py`: an Owner may set `sprint_budget_cents` (and
`budget_warn_percent`, default 80) in the company's limits, read through
`platform/company_limits_setting.stored` (an out-of-range stored budget
keeps the strict side, issue #925). Before a task's
model turn the worker reads the sprint's cost as the platform priced it from
the proxy's usage (`services/models/run_cost`), never a figure an agent
reported. At or past the budget the sprint pauses with the reason, the task
waits as `todo`, and a `sprint_budget_reached` audit row records the
incident; a cost that cannot be priced pauses it too. Past the warning share,
once per sprint, a `sprint_budget_warning` row and a Glassroom event say so.
From Paperclip's budget policies (MIT).

### No agent turn without a workspace daemon

`daemon_gate.py`: before the worker claims a task, when no daemon heartbeat
was heard within `DAEMON_HEARTBEAT_OFFLINE_SECONDS`, a `workspace.status`
request asks; only NATS's "no responders" counts as absent (a timeout is
unknown and the task runs). After a run, one whose workspace tool calls were
all answered "no responders" (`daemon_absent` on each observation) is not
handed to review. Either way the sprint pauses with the reason (run
`./scripts/start-daemon.sh`, then resume), the task goes back to `todo` with a
`paused` event (no rework counted), a `sprint_daemon_absent` audit row records
the incident once per pause, and the Glassroom shows
`sprint.paused_daemon_absent`. Mirrors `sprint_budget.py`.

### One task's error never stops the review cycle

`worker/cycle_guard.py`: the cycle serves every company in one round, so each
task's step (review, retry, dispatch) and each stage runs guarded. An error
is rolled back and logged with the task or sprint it was about, and the round
goes on, dispatch included. A task whose step raises three rounds in a row is
blocked "for manual triage" with the error on its board, as a crash loop is
(`replicas.CRASH_LOOP_NOTE`), so a person sees it in the inbox. An outage of
NATS or the database is logged and never counted against a task. An error in
recovering a dead replica's task, or in a sprint's dependencies or close, has
no task to block: it is logged every round. The counts are the process's own.

A task may be queued twice, by the outbox when it is created and by the
cycle's dispatch while it is still `todo`, under different message ids. It
runs once: the task's lock and the conditional claim from `todo`
(`replicas.task_lock`, `replicas.claim_todo`) let one of them through.

### A test command that found no tests holds the task

`platform_hold.py`: when the delivery gate names a platform problem
(`delivery_gate.PLATFORM_PROBLEMS`: `TESTS_NOT_FOUND`, the Verifier's
`tests_run` check unverifiable with `cause: "no_tests"`, read from the
daemon's exit status and output; and `VERIFIER_FAILED`, the Verifier itself
raised and `worker/record` recorded the run unverifiable with the error,
`agent_run_service.record_verification_failure`, instead of leaving it with
no verification for the gate to let through), the review stage does not send the task
back. It blocks it with the gate's observation and "blocked for manual
triage": no `NEEDS WORK:`, no rework counted, nothing the worker retries or
reviews again, and no ScrumMaster triage. When every task of the sprint that
delivered is held for that same problem, the sprint pauses with the reason
(`No delivery of this sprint could run its tests: …`, `pause_kind`
`tests_not_found`), a `sprint_tests_not_found` audit row records it once, and
the Glassroom shows `sprint.paused_tests_not_found`. A sprint where another
delivery's tests did run goes on. A person fixes the test command or where
the tests are, sends the held tasks back and resumes. Run 2 of the
self-hosting owner action (2026-11-24) spent its 2M-token budget on code
reworks for a test command that looked in the wrong folder.

### Routines

`routines.py`: a Manager writes a routine (a title, a description, the hired
role that does it and a `routine_schedule`) with
`/v1/companies/{id}/routines` and `/v1/routines/{id}`. The `routine_scheduler`
worker checks every minute; a due routine opens a sprint `Routine: <title> —
<date>` with its one task, queued like any other, so the run window, the
sprint budget, the Verifier and QA apply. While the sprint it opened last is
still open, the occurrence is skipped. Replicas claim an occurrence with a
conditional update, so it runs once. Every change, run and skip is an audit
row (`routine_*`). From Paperclip's routines (MIT).

`routine_revisions.py`: each change that alters a routine writes its next
numbered revision, a whole snapshot (`GET /v1/routines/{id}/revisions`). A
run records the revision and the variable values it used in its
`routine_ran` row; "run now" may give values, a scheduled run takes the
defaults and is skipped when a required one is missing. `POST
/v1/routines/{id}/revisions/{number}/restore` (Manager) puts an earlier one
back as a new revision with `restored_from`. From Paperclip's routine
revisions and variables (MIT).

### Sprint control and autonomy

`sprint_control.py`: start, pause, resume, stop and dispatch (all Manager).
A pause's reason and its code (`pause_reason`, `pause_code`) are written by
`pause` and cleared together by `clear_pause`.
A provider out of credit pauses the sprint with a `pause_reason` and puts the
task back to `todo`; a transient model failure re-queues it at most
`MAX_TRANSIENT_RETRIES` (3) times, then blocks it, and a final answer that was
only a tool call written as text re-queues it once (`MAX_TOOL_CALL_AS_TEXT_RETRIES`,
a new attempt with a fresh tool budget), then blocks it. Autonomy (Manager to change):
at 1 every QA-approved task waits for a person, at 2 only high-risk ones, at 3
follow-ups and procedures also run on their own.

### What the Live page reads

`live_state.py`, `GET /v1/sprints/{id}/live_state` (Viewer): the Live page's
statuses from the records (issue #766).

- `working`: the runs in flight now, only while the sprint is `active` or
  `needs_split`. `in_flight.py` registers an assignee's run of a claimed task
  (`kind: task`, around `task_run._run_claimed_task`) and QA's review
  (`kind: review`, around `qa_review._qa_review`) for as long as the call is on
  this process's stack; what another process runs is seen through the lock it
  holds (`pg_locks`), an `in_progress` task's or a review's
  (`locks.TASK_REVIEW`), with `since: null`.
- `pause_kind`: why a paused sprint is paused, read from the reason its pauser
  wrote: `person` (none, or "Paused by"), `no_credit`, `nothing_done`,
  `budget`, `acknowledgement`, `project_folder`, `daemon`, `tests_not_found`, else `other`. The board's sprint has
  it too.
- `closed_at`: a completed or cancelled sprint's latest sealed progress
  snapshot (naive UTC).
- `tiles`: `active_agents` (distinct roles in `working`), `agent_failures`
  (the sprint's `review_failed` and `retried` events), `blocked_tasks`,
  `open_reworks` (tasks not done or discarded with an unanswered rework
  request), `last_agent_event_at` (newest event whose actor is a role),
  `daemon` (heartbeat liveness, `services/workspace/daemon_liveness`) and
  `previous_sprint` (the company's latest completed sprint before this one).

### The run window

- `preconditions.py`: the project folder and the Owner's acknowledgements a
  sprint needs before it runs (see Rules); a task queued by another path pauses
  its sprint. Sprint 0 of a company created without a folder stays `planned`
  and `POST /v1/init_company` answers `start_refused`.
- `acknowledgement_expiry.py`: an hourly worker that writes one
  `acknowledgement_expiring` notice per Owner seven days before the last
  acknowledgement a configuration needs ends (in its last third when it lasts
  less than 21 days). A renewal that lasts longer, or a setting that no longer
  needs it, warns nobody.
- `run_window_gate.py`: outside the company's run window, and unless the sprint
  is `urgent`, no ready task is queued and the worker holds a task before its
  next model turn; a running model call is never cut. Each hold and release is
  a task event by the System with the instant the backend computed; neither
  changes the task's status. A lifecycle worker releases due sprints, so a
  restart releases from the database alone. The setting is in
  [platform](platform.md), the window in [contracts](contracts.md).

### Moves on the board

- `board_moves.py`: a Manager moving a card to To do starts it, recorded as a
  send-back so the rework budget restarts; a `completed` or `cancelled` sprint
  is reopened, an archived one is a 409. A move to Discarded needs the
  person's reason as the comment (422) and a task in To do or Blocked (409);
  the task is settled, never dispatched or carried over, and a task waiting
  on it is held for a person. Moving it to To do reopens it.
  `person_fields` records who made each change from the signed-in session
  (`sod.actor_of`): an API token is named as itself with its creator's
  account; no signed-in person is `identified: false` (issue #767).
- `sprint_close.py`: a second close after a reopening answers
  `reclosed_after_reopen` and skips what happens once.
- `carry_over.py`: moves a task blocked for a person into another open sprint
  of the company, once per task, within `SCOPE_HARD_MAX`.
- `task_edit.py`: a Manager edits a `todo` or `blocked` task's title or
  description with a reason; the change is a chained `edited` event with both
  sides.

### Editing and removing a sprint

`sprint_archive.py`: `PATCH /v1/sprints/{id}` (Manager) edits name, goal and
duration. Delete is Owner only (never a token or the Manager agent:
`delete_sprint` is in `ALWAYS_ESCALATE`) and only for a halted sprint. A sprint
with any evidence (runs, events, messages, audit rows about it…) is archived
instead, stays readable by id, and an Owner may unarchive it.

### The Developer's prompt

- `worker/prompt`: the read-only context (memory, lessons, done tasks,
  standards, procedures); a failing reader leaves its section out. Its
  output format sections (`file_instructions`, per edit format) end with
  `SMALL_EDITS` wherever edit blocks are offered (`auto`, `search_replace`;
  not `whole`): a large change as several small edit blocks or
  `workspace__edit` calls, short replies, never a whole-file rewrite, since
  a long reply can be cut off (issue #782, point 6).
- `worker/prompt_budget`: the prompt as named sections in cache order. Over
  `PROMPT_BUDGET` whole sections go, least important first, named under
  `## Left out of this prompt`; priority 0 (format, task, brief, review
  feedback) is never cut. The measure goes on the run's evidence as an
  observation of the backend's own; a section that gives an outcome (the
  related code's) has it under `section_outcomes`, apart from the cut.
- `worker/related`: the seeds of the `## Related code` section, by origin
  (the approved architecture's modules for the task's requirements, files
  earlier runs wrote, paths the task's text names: `task_paths`, which the
  sprint board's notes share), and `section`, the prompt section with its
  outcome ([design](../design/code-graph-context.md)).
- `worker/wiki_section`: the company's wiki pages in force for the task.
- `worker/project_instructions`: the `## Project instructions` section, the
  project's own `AGENTS.md` / `CLAUDE.md` chain (and `.local` overlays) from
  the root down to the folders the task names, read by the daemon
  (`workspace.instructions`, PROTOCOL.md §5.17) within
  `PROJECT_INSTRUCTIONS_MAX_BYTES`. Framed as the project owner's guidance:
  untrusted project content, context never evidence, below La Fabrique's
  rules (it cannot change the role, the tools, the deliverable or the
  checks), each file in a tagged block its content cannot close, redacted
  as reads are. After the standards and procedures in the Developer's prompt
  (stable, cut at priority 3); appended to the Architect's consultation and
  QA's review (`review_prompt.project_context`). Its outcome (the files with
  the sha256 the daemon read, what was left out) is on the prompt measure.
  After DeepSeek Harness's `agent-instructions` (MIT; no code taken). A daemon
  that announces it does not serve the subject is not asked; no answer leaves
  the prompt as before.
- `worker/today`: one line with today's UTC date (no time) from the backend's
  clock, between the lessons and the task in the Developer's prompt and at
  the end of the Architect's consultation and QA's review: it changes once a
  day, so it barely moves the cached prefix. After DeepSeek Harness's
  `latest-reminder` and `time-context` (MIT; no code taken).
- `worker/sprint_notes`: writes a delivery's `NOTE … END` blocks to the sprint
  board and puts the relevant notes in the prompt.
- `task_routing.py`: estimates the task's difficulty and routes its model; the
  estimate is an `estimated` event and goes on the run's evidence.
- `edit_plan.py`: the Architect's edit plan in architect/editor mode (off by
  default; [models](models.md)).
- `worker/architect_brief`: the Architect's brief (`worker/execute`,
  `_consult_architect`) runs through the tool loop with the workspace's read
  tools (`review_tools.for_step` for the `architect_brief` step: list,
  read, search, find_file, read-only Git and a document's text when
  announced, on the task's root; no edit, move, delete, lint or test run)
  and, since the step allows research (R and S), the research tools beside
  them (`research__package`, `research__advisories`, a fetch of the allowed
  hosts: `research_tools.company_toolbox`, attached with
  `board_tools.attach` within the same rounds; never without the reads),
  for at most
  `ARCHITECT_TOOL_ROUNDS` rounds. Each call is an observation on its turns in
  `audit_log` (`details.tool_calls`); the brief is a claim, and a tool call
  typed as text is no brief. Without the daemon it is one plain call. It also
  builds the Architect's agent and system prompt from its row
  (`architect_agent`, `system_prompt`).
- `worker/execute_tools`: the execution turn's toolbox, moved out of
  `worker/execute`: the task's step (`tool_steps.execution_step`: a
  documentation task is the `documentation` step), `toolbox_for` for that
  step and the role within the model's limits, the record tools on a rework,
  and `tools_offered` with the step, its families and its write scope.
- `worker/board_record`: the record tools' scopes and offer
  (`tools/board_tools`: `board__task`, `board__evidence`; the readers moved
  to `tasks/task_records`, so planning reads them too). The scope is the
  turn's company and its task plus the tasks it depends on (`task_scope`), or
  for the ScrumMaster's triage the task's sprint (`sprint_scope`), read from
  the database; the readers split each record into observations (events' kinds,
  actors, statuses and times, the system's and gates' own text, the
  Verifier's checks, the files' sha256, `tools_offered`, the round count) and
  claims (comments, verdicts, rework requests, the plan's words, the
  producer's model, claims and deliverable). `offer` puts them beside the QA
  review's reads and the Architect's brief tools, and `on_rework` beside an
  execution turn's tools on a rework, within the turn's rounds; a turn
  offered no tools gets none.

### Delivery and QA

- `worker/delivery_comment`: the board's comment on a delivery (moved out of
  `worker/deliver`), with its code (`contracts/text_codes`) and the Verifier's
  observation quoted.
- `worker/deliver`: the files to the daemon (`workspace.generate`, or queued on
  `workspace.deliver`). A documentation turn's answer delivers documentation
  only (`docs_scope`, `contracts/tool_steps.writable`: a TechWriter, or a task
  whose kind is documentation): a block naming another path is left out, the
  review payload says so, and the run's evidence records `docs_write`
  (`refused`, `reason`), the backend's decision.
- `refuted_undo.py`: without Git, a delivery the Verifier refutes is undone at
  once from the daemon's snapshot (`workspace.undo`, audited as
  `run_delivery_undone`), so the shared folder holds only verified work; a
  file another task changed since is a conflict that touches nothing. A file
  already back to its bytes from before (QA's acceptance test, which
  `delivery_checks.guard_test_files` writes back over the delivery's edit
  before the Verifier refutes it) is no conflict: the daemon lists it as
  `unchanged` and undoes the rest (issue #774). The next attempt is told it
  starts from the files as they were.
- `folder_baseline.py`: without Git, before a delivery's tests run, records
  which tests failed in the folder's latest run for another task whose
  delivery is still there (`test_baseline`), so the Verifier does not blame
  this delivery for them.
- `repeat_delivery.py`: a delivery refuted for its code that sends the same
  files, byte for byte, as the refuted attempt before it (the backend's own
  sha256 of what it sent, `evidence.expected`) is blocked for a person at once
  instead of going back again. An unconfirmed delivery may always be sent
  again. From Paperclip's rewake throttle (MIT).
- `delivery_checks.py`: guards the acceptance tests on a task branch; a test
  written on a sibling branch is not run against this task, and a sibling's
  test file the branch holds in the base's earlier version, which the
  delivery did not write, is listed in `acceptance.base_version`, not called
  an edit.
- `changelog_observe.py`: after a delivery that writes a changelog fragment,
  records what the Verifier's `changelog_matches_diff` check reads
  (`evidence["changelog_diff"]`): the daemon's diff of the delivery's commit
  against the merge base, the fragment at that commit and the cited and
  changed files at the merge base (`workspace.git.read_at`, sha256 computed
  here), and the issue the sprint's objective names.
- `company_standards_delivery.py` (issue #700, part 2 and the review of
  #790): a task settles its company standards when it starts (its first
  prompt, the task worker's or a console producer's, else its first
  delivery): the version in force then, or none
  (`backlog_items.company_standard_set_id`, migration 0066, and
  `company_standards_pinned_at`, 0067). Every re-attempt keeps what was
  settled, so a set activated after a task started with none never judges
  it. The prompt gets the pinned set's standards that bind the role under
  "Company standards", after the catalogue and before the procedures. After
  a delivery it records `evidence["company_standards"]` for the Verifier
  (a pin it cannot read is recorded as an `error`, unverifiable and held):
  each guard of the set re-hashed here from bytes the daemon sent, at the
  delivery's commit when there is one and always from the working tree as
  the delivery's tests left it (`workspace.git.read_at` with `worktree`;
  an answer without the flag, from an older daemon, is refused); the bytes
  a `forbid_pattern` or `max_lines` standard needs that the backend cannot
  confirm itself (an edit block, a file the autofix changed), read fresh;
  and each applicable `command` standard (a deletion counts as touching its
  `paths`) run in its folder in the delivery's sandbox
  (`delivery_commands`). Right before each run its guards are read from the
  working tree again, and it runs only when they are the activated bytes.
  A command never runs outside an isolated sandbox (the company's
  `container` or `bwrap`, or the daemon's floor), in a folder that is not
  shell-safe, with the delivery tests off or when the files were not
  written; `not_run` says why.
- `worker/standards_round` (issue #700, part 3): at a sprint's close
  (`procedures_round.learn`). It measures the version in force
  (`learning/company_standards_measure`) before the ScrumMaster is asked, so
  the request shows that close's numbers (the triggers, then rework, the
  claimed-not-verified share and each standard's refutations as
  information), and tells the team when the numbers flagged it (its revert
  waits as a draft) or kept it. It turns the
  ScrumMaster's `STANDARD` blocks from the same answer into drafts read at
  the default branch's head like an import, citing the retrospective's
  numbers apart from the agent's reason (a claim). A block that adds a
  `command`, does not parse, or repeats a version reverted, rejected or
  waiting is dropped with the reason. Once per company it writes the
  every-delivery commands as a draft (`planning/every_delivery_migration`).
  Nothing it does changes what is in force: an Owner activates.
- `worker/changelog_prompt`: a task whose title or description names the
  changelog or a fragment gets the `changelog_diff` prompt section: describe
  only what the diff shows, calling `workspace__git` `changed` and `diff`
  first. Off with `PROMPT_SECTIONS_OFF=changelog_diff`.
- `delivery_suites.py`: runs the suites of the folders the delivery wrote in and
  the company's every-delivery commands in the sandbox, for the Verifier's
  `required_commands` check. `every_delivery` is deprecated (issue #700,
  decision 6): each record carries the notice, and a command the task's
  pinned standards already run as a `command` standard in the same folder
  is not run twice (`evidence["every_delivery_retired"]`).
- `worker/review_evidence`: QA's review also lists each company standard
  finding the Verifier recorded, with where it is (decision 10).
- `delivery_autofix.py`: before the tests, runs the project's own fixer (ESLint
  when its lint script runs it, Ruff when configured; safe fixes only) on the
  files the delivery wrote, in the sandbox; what changed (the daemon's
  sha256 before and after) is committed apart on the task branch
  (`workspace.git.commit`) as the platform's commit, which becomes
  `git.commit`. Never QA's tests, only under the Git workflow and with every
  daemon announcing the subject. The company's `autofix_commands` (command and
  the files it regenerates) run there too, for a delivery that changed code:
  La Fabrique's regenerates the protected-path list and its CODEOWNERS lines
  (`scripts/protected_paths_data.py --grow-only`). Issue #782.
- `branch_overlap.py`: after a delivery lands on its task branch (Git
  workflow on, every daemon announcing `workspace.git.overlap`), asks the
  daemon, in the background, whether that branch would conflict with each
  other task branch of the sprint (`git merge-tree --write-tree`, no worktree
  touched). Each conflict is the System's `integration` event on both tasks,
  rendered with `board.OVERLAP_PREFIX`, the files and both commits in
  `payload["overlap"]` (`observed: true`): an observation that moves no task
  and is never a verdict; the same conflict is written once per task. Never
  fails or delays the delivery; a git older than 2.38 is logged as
  unverifiable. Once one of the two is done, the other's next attempt starts
  from a worktree into which the daemon merged the done task's branch
  (`workspace/git_workflow.task_spec`'s `update_from`, merged at
  `workspace.console.prepare`; merge, never rebase; a conflict resolved by
  rule or aborted with nothing written); `record_updates` writes what the
  daemon did on the task (`payload["branch_update"]`), once per source
  commit. Issue #781, point 1.
- `task_branch_resolution.py`: when that `update_from` merge conflicts and no
  deterministic resolver or verified `git rerere` replay applies, asks the
  DevOps agent, before the attempt's first turn, to resolve the first
  conflict region by region on the task's own branch, with the integration's
  prompt and answer format (`contracts/conflict_prompt`, `TASK_SIDES`), and
  hands the answer to the daemon's `workspace.git.resolve` (a task branch,
  announced as its `task_branch` feature), which commits a merge only when
  every check holds. The answer is a claim (`claim`), the daemon's report the
  observation (`observed`); both go on the task's `branch_update` event as
  `resolution`, and the entry becomes `resolved` (method `devops`) only with
  the daemon's commit. Once per done task's commit, at most `MAX_PER_TASK`
  per task; the request goes through the bridge the worktree was prepared on
  (`tools/task_worktree.request`); the stages never reach the evidence.
  A lock file is never put to DevOps: the daemon regenerates it after the
  other files (`contracts/lock_files`, issue #1014).
  Never raises. Issue #781, point 1.
- `delivery_faults.py`: opt-in, once an implementation task's criteria pass:
  asks the daemon to plant small faults in the lines it wrote and to run the
  criteria's tests against each (`workspace.faults`).
- `delivery_static.py`: runs the stack profile's `lint` and `typecheck` in each
  folder the delivery wrote in (the root's for a file in no folder), records
  what had to run in `static_expected`, and refuses a lint that may rewrite
  files (`edit_lint.writes_files`). Nothing runs without a report of the
  files written; a sprint's integration passes the files the daemon saw the
  sprint change against its base (`changed`, issue #781 point 4), and keeps
  each output (`outputs`) for the same check at the base
  (`release/integration_baseline`). Issue #782.
- `docs_checks.py`: for a delivery that writes documentation, runs the stack
  profile's `docs_build` in the sandbox and looks up the project names its
  fenced snippets use in the daemon's code graph, for the Verifier's
  `docs_build` and `docs_snippet_names` checks (`worker/deliver` calls it
  after the signatures; never blocks the delivery).
- `worker/board_writes`: every board transition as a task event; a `verified`
  event names the run's latest verification.
- `worker/quality_gate`: the form check before QA.
- `answers.py`: reads a model's answer before anything is recorded.
- `review_digest.py`, `worker/review_prompt`, `worker/review_evidence`: what QA
  sees: every file within a fixed size, the agent's message labelled as a
  claim, the platform's observations marked as ones a review does not settle.
  The `changelog_matches_diff` check is listed first and whole.
  The index's sizes are the daemon's measurement of each file on disk after
  the write (`review_digest.measured`: lines, bytes, lines added and removed,
  from `file_diff.describe_change`'s `lines_after`), never the size of the
  edit block the answer sent (issue #782).
- `worker/qa_review`: the verdict (only `APPROVED:` or `NEEDS WORK:`) and the
  one rework budget per task (`MAX_REWORKS`, or the company's `max_reworks`).
  A task assigned to QA is reviewed by the Architect, so no role reviews its
  own work (`worker/review._reviewer_role`; QA when no Architect is hired).
- `worker/scope_review` (issue #782, point 2): the changes the task does not
  ask for, which the Verifier's `out_of_scope` check lists with an id and its
  hunk, are shown to QA after the observations; QA answers one line per block
  (`SCOPE S1: ACCEPT — …` or `SCOPE S1: SEND BACK — …`, the words kept in
  English). An approval that leaves a block undecided is a failed review,
  retried like an answer without a verdict; an approval that sends one back
  becomes `NEEDS WORK` with the blocks, their place and QA's reasons, so an
  unasked change nobody accepted does not ship; a block both accepted and sent
  back counts as sent back. QA's decisions are its claims, kept in the
  `reviewed` event's payload (`scope_decisions`, with each block's key), never
  in the Verifier's check. QA decides every block still open on the task
  (`pending`), not only the latest attempt's: the latest run's blocks, then
  each earlier run's while the daemon's diff of the task branch against its
  base (`workspace.git.diff`, `branch_view.read_reply`) still shows its lines,
  or cannot say; a block QA accepted in any review (its key) is closed. More
  open blocks than `SHOWN` hold an approval for a person (area `scope`). The
  blocks sent back come first in the review text, every place kept within
  `NOTE_CHARS`, under the cuts the text goes through before the Developer
  reads it.
- `worker/review_hold`: whether an approved delivery waits for a person: a high
  risk tier or a protected path, the company's autonomy level, or a delivery
  that wrote no file (nothing the Verifier could check).
- `worker/qa_review_reads`: before the verdict, QA may read the delivery with
  the read-only workspace tools (`tools/review_tools`) through the Developer's
  tool loop, for `QA_REVIEW_TOOL_ROUNDS` rounds. The verdict keeps the same
  messages, client and parser; an answer without a verdict falls back to the
  single tool-less call unchanged, and so does a review with no recorded
  delivery or no daemon. Each reading round is a `qa_review_read` audit turn,
  priced but outside the QA rate; the calls' observations go on the verdict's
  turn (`tool_calls`). The record tools (`worker/board_record`) go beside the
  reads.
- `worker/messages`: hand-over messages (claims) and the ScrumMaster's triage of
  an escalation.
- `worker/triage_reads`: before its decision on a blocked task, the
  ScrumMaster may read the task's root with the read-only workspace tools
  (`review_tools.for_step`, step `scrum_decision`: read only) for
  `SCRUM_TRIAGE_TOOL_ROUNDS` rounds. Each reading round is a
  `scrum_triage_read` audit turn and the final one carries the calls'
  observations (`tool_calls`); the decision stays a claim, parsed as before.
  No daemon or root, 0 rounds, or no decision after the reads: today's single
  call (`scrum_master.ask_triage`). The record tools go beside the reads
  (`board_record.offer(..., sprint=True)`), scoped to the blocked task's
  sprint (`sprint_scope`); never without the reads.

### Closing a sprint

`worker/close`: the retrospective, one close across replicas, and at a first
close the procedures round (`worker/procedures_round`: keep or revert
procedures by the board's numbers; first, `worker/resolver_round` keeps or
reverts the DevOps merge-conflict procedures, role `ConflictResolver`, on the
conflict metrics, `contracts/conflict_counts`, issue #781, and a failure there
leaves the board's evaluation for the next close) and the wiki compile (`wiki_close.py`, which
never raises).
`worker/close_listing` lets the closing thread read the project's listing
through the daemon for the follow-up plan (`bind` before the close, `current`
in `_plan_follow_up`; at most `LISTING_WAIT_SECONDS`, else the backend's own
listing).

Who closes: a worker approval closes its sprint on the spot, and the review
cycle (`worker/review._closing_candidates`) looks at every `active` sprint and
closes each one that has settled (`dependencies.sprint_settled`). That covers
a sprint whose last task a person moved to Done or Discarded on the board
(`PATCH /v1/backlog/{id}`), which does not close the sprint itself; it closes
within one cycle (issue #766). A paused, planned or cancelled sprint is not
`active` and is never closed this way.

### A task's workflow, read-only

`workflow_view.py` (issue #829, [`WORKFLOWS.md`](../WORKFLOWS.md), slice 1),
`GET /v1/tasks/{id}/workflow` (Viewer). No workflow can be configured yet,
so a task resolves to the built-in for its kind, else the default
(`contracts/workflows.builtin_for`), with `run_tests` while
`DELIVERY_TESTS_ENABLED`; the answer carries the definition, its sha256 and
the validator's reading. The budgets are the ones the loop applies
(`qa_review.rework_limit`, one per task since #766, with its source, and
`review.MAX_QA_REVIEW_FAILURES`) beside what the task used. Each step's
state (`pending`, `running`, `done`, `sent_back`, `blocked`, `waiting`,
`not_needed`) is read from the task's latest attempt, its events from the
last `claimed` on, with the events, runs and Verification it rests on: the
quality gate is `produce`'s, the delivery gate `verify`'s, QA's verdict and
review failures `review`'s, a risk hold `approve`'s. The terminal guard reads
the latest Verification (`record._latest_task_verification`, what the
delivery gate reads), QA's verdict and, for a delivery in review, the hold
reasons from `worker/review_hold.person_hold`, the function the review
stage calls; a recorded risk hold is shown as recorded. It writes nothing.
Since slice 3 it shows the version a task's run pinned (or, for a task not
started, the active version it will pin) with the engine's own check of it
(`workflow_engine.check`).

### A company's stored workflows

`workflow_definitions.py` (issue #829, [`WORKFLOWS.md`](../WORKFLOWS.md)
§7.2, slice 2), routes in `routers/workflows.py`. One row per version of a
named workflow (`models/workflow.py`). The backend sets the version and
computes the sha256 over the definition as the validator keeps it; a version
is never edited, `/revise` opens the next. A Manager drafts and validates
(`check`: the validator on the stored graph today and whether the digest
still holds); only a signed-in Owner activates, deactivates or rejects, never
an API token or the Manager agent (`change_workflow` is in `ALWAYS_ESCALATE`).
Activation is a 409 while the validator refuses anything or the digest no
longer matches, and retires the active version of the same name in the same
transaction (conditional updates, one active version per name by a partial
unique index). Each change is audited. Since slice 3 `check` also says what
the engine cannot run yet (`contracts/workflow_plan`), and activation is a
409 `engine_unsupported` while anything remains, or `kind_taken` while
another active work version applies to the same task kind.

### The engine: the workflow a task runs

`workflow_engine.py`, `worker/workflow_stage.py` (issue #829,
[`WORKFLOWS.md`](../WORKFLOWS.md) §7.3, slice 3). Since slice 5 (§7.5) a
task resolves, most specific first, from the binding for the `todo` column
it was claimed from and its kind, then that column for any kind
(`workflow_bindings.resolve`), then an unbound active work version by its
kind, then the built-in. At the claim (`worker/intake`) a task whose run started after the version's
activation gets a pin (`task_workflow_runs`: the definition's id, name,
version, graph and sha256), kept across re-attempts until the task is done
or discarded; a built-in pins nothing and writes nothing, so the loop is
today's. Every use recomputes the pinned sha256 against the pin and the
stored version and reads the plan again; a mismatch, a definition the engine
cannot run or two active versions for one kind block the task for a person
(audited `workflow_refused`), never a fallback. Under a pin the terminal
guard joins the holds (`worker/review_hold`): no approval closes a delivery
whose latest Verification is not `verified`. A pinned workflow without
review is decided by `worker/workflow_stage` before QA: `closed_on_evidence`
(actor `system`) when the guard asks no person, else a `risk_hold` for a
person. A pinned definition's `limits` replace the company's rework budget
and the three unusable reviews for the task (`workflow_engine.budget`, read
by `worker/qa_review.rework_limit`, `worker/quality_gate` and
`worker/review`), each within the ceiling of 5 the validator holds.

Since the second part of slice 5 (§7.6) a pinned definition may name
several `review` steps, each by a catalogue role, one after another:
`worker/review_steps` resolves each step's reviewer (a self-review goes to
the Architect when one is hired, as today; with two reviews or more a
reviewer who is the assignee, or two steps that come to one role, block the
task for a person, `review_role`) and the next one the current delivery
still needs; an approval before the last is a `reviewed` event naming its
`workflow_step`, and the task stays in review. Only the last review's
approval meets the hold check. An `approve` step with `when: always` holds
every approval for acceptance (`workflow_engine.approve_always_reason`, in
`worker/review_hold`), and its `approver` narrows who may accept
(`workflow_engine.approvers`, read by the Manager agent's inbox through
`sprint_control.workflow_approvers`).

Since the third part of slice 5 (§7.7) a pinned definition may count rework
per source (`limits.rework_counting: "per_source"`): the text gate
(`worker/quality_gate`), the delivery gate (`worker/delivery_send_back`,
moved out of `worker/review`) and each reviewer by name spend a budget each
(`workflow_engine.reworks` and `record_for`, over
the tasks context's existing `rework_requests_by_from_events` and `board.rework_requests_by`); with one shared budget, or a
built-in, the count is today's. Its `notify` steps are recorded by
`worker/workflow_notify` as a `notified` task event (actor `system`, no
text, no status) once per attempt, when the review stage passes the steps
each follows (the delivery gate for `produce`, `run_tests` and `verify`; a
review's approval). The loop never imports `integrations`: the webhook
watcher turns the event into a delivery, and nothing waits for it.

Since slice 7 (§7.10) reviews that become ready together run side by side.
`contracts/workflow_plan` gives each review its `group` (one ready set) and
refuses a later step that does not wait for every branch (`engine_join`).
`worker/review_steps.next_step` names the group's `branches` whose reviewer
has not approved the current delivery, and `worker/review_branches` runs
them: one review session per branch, the model calls concurrent and at most
`PARALLEL_REVIEWS` (3) at once, every write afterwards in the group's order.
Each verdict is a `reviewed` event naming its `workflow_step`; the platform
joins them from those records: any `NEEDS WORK:` decides at once through
`worker/qa_review._decide` (today's send-back, from the shared budget or
the asking reviewer's own), every branch's approval lets the last group's
last approval meet the hold check and the terminal guard, and a failed
branch leaves the join open for the next cycle. The deciding verdict names
the join (`workflow_join`). `worker/qa_review_announce` holds the verdict's
Glassroom announcements, moved out of `worker/qa_review` at its size limit.

Since slice 9 (§7.12) a pinned `produce` step may require the console
producer (`producer: console`). `worker/workflow_produce.producer_of`, read
by `worker/task_run._produce` before the Architect's brief, checks the pin
and answers `llm` (a built-in, or `producer: llm`: today's producer, the
company's console producer for the role when one can run, else the model),
`console` (`console_host.produce_required`, which never hands the task to the
model), or `refused` (the pin no longer checks out: blocked for a person).
A required console producer that cannot run, with nothing run, blocks the
task for a person (`workflow_produce.hold`: payload reason `workflow
console_unavailable`, audited `workflow_producer_unavailable`) and keeps the
pin in force; a run that ran and delivered nothing is recorded and blocks
the task, as today.

### Bindings: which workflow a column runs

`workflow_bindings.py` (issue #829, [`WORKFLOWS.md`](../WORKFLOWS.md) §7.5,
slice 5), routes in `routers/workflows.py`. A binding (`workflow_bindings`,
`models/workflow.py`) names a work workflow by name for a `todo` column (the
status's own or a custom one) and, optionally, a task kind; its version in
force is the name's active one. `slot`, computed by the backend, keeps one
binding per point. Only a signed-in Owner binds or unbinds (audited
`workflow_bound`, `workflow_unbound`). The claim records the custom column
it took the card out of (`left_board_column_id`, written by
`tasks/task_events.record`), and that column is what a binding resolves
from; the pin names its binding. A bound column cannot be removed
(`column_bound`), a bound workflow cannot be deactivated (`workflow_bound`),
a binding's kind must fit the workflow's `applies_to`, and a bound name
takes no part in `kind_taken`. Since slice 8 the `done` point (the Done
status's own column, where a closing task lands; a custom `done` column is
`column_not_landing`) takes an after-done workflow and the sprint's close a
sprint workflow (`resolve_point`), each only of its lifecycle
(`lifecycle_mismatch`).

### After-done and sprint workflows

`workflow_release.py` (issue #829, [`WORKFLOWS.md`](../WORKFLOWS.md) §7.11,
slice 8). Only a binding puts one in force. It pins a
`ReleaseWorkflowRun` (`models/workflow.py`, apart from `task_workflow_runs`):
an after-done run for each task that closed `done` after the binding and the
version's activation (`pin_due_after_done`, the `done` event as the unique
`trigger`), a sprint run on the integration job written at the close
(`pin_sprint`). `checked` recomputes the pin's sha256 against the pin and the
stored version and asks the plan again before every step; a mismatch ends
the run `refused`, audited `workflow_refused`, never half-run, and never
moves a task. The release context runs the steps (`release/workflow_runs`)
and reaches this module through `sprint_control` (`pin_sprint_workflow`,
`pin_due_after_done`, `checked_release_run`). `sprint_view` answers
`GET /v1/sprints/{id}/workflow` and `task_after_done` the task page's
after-done section. Nothing bound: nothing is written, and the close runs
today's integration and draft request.

### Measuring versions, and the revert

`workflow_measure.py`, `workflow_revert.py` (issue #829,
[`WORKFLOWS.md`](../WORKFLOWS.md) §7.8, slice 6), run at each close by
`worker/procedures_round._measure_workflows`, before the procedures. An
activation fixes a work version's baseline (the last two completed sprints'
tasks of its kind) and the version it replaced (`replaced_id`). The tasks
pinned to it in the next two completed sprints are measured by the board's
numbers (rework per task, blocked share, first-attempt share; never an
agent's report) and judged by §3.6's tolerances, the rework and blocked ones
read from `learning/procedures`; fewer than ten tasks on a side is
`unmeasured`. Clearly worse, the platform reverts it
(`workflow_definitions.revert`: the version becomes `reverted`, the retired
version an Owner had activated and it replaced is active again, audited
`workflow_reverted`) only when that version is intact, valid, runnable and
fits the name's bindings; otherwise the version stays in force, `flagged`.
The Owners get a `workflow_reverted` or `workflow_flagged` notice and the
team a message. Tasks already pinned keep their version.

### The ScrumMaster's proposed versions

`workflow_proposals.py` (issue #829, [`WORKFLOWS.md`](../WORKFLOWS.md) §7.9,
slice 6). The procedures round's one request to the ScrumMaster
(`worker/procedures_round`) carries the work versions in force with their
measured numbers, the ones reverted or rejected, and a fixed `WORKFLOW` …
`WHY:` … `END` block; `worker/procedures_round._propose_workflows` reads the
answer after the company standards round. A block is a claim: it is dropped,
with a named reason audited `workflow_proposal_dropped` and told to the team,
when it is not one JSON object, the row cannot hold it or its name is a
built-in's, it is not a `work` workflow (`lifecycle_later`), the validator
refuses it (`workflow_invalid`), the engine cannot run it
(`engine_unsupported`), its steps are those of a version the company already
has (`already_decided`, by `proposal_sha256`, the digest without name and
version: a reverted or rejected version is never proposed again), or three
proposals already wait (`too_many_open`). One block is read per
retrospective. Otherwise it is a draft (`workflow_definitions.draft` with
`proposal`): a revision of its name's latest version or a first version,
with `proposed_by`, the agent's reason (`proposal_claim`) and the platform's
numbers (`proposal_evidence`) in separate columns, audited
`workflow_proposed`, and the Owners get a `workflow_proposed` notice.
Nothing activates it at any autonomy level: an Owner does, through the
existing route.

### Custom board columns, as views only

`board_columns.py` (issue #829, [`WORKFLOWS.md`](../WORKFLOWS.md) §7.4,
slice 4), routes in `routers/board_columns.py`. A company's columns
(`board_columns`, `models/workflow.py`), each a label and a position over
exactly one of the six statuses, fixed once added. `place` puts a card in
one of its status's columns (`BacklogItem.board_column_id`) through a
conditional update on the status it has: no status change, no task event,
no `updated_at`. A move to another status is `PATCH /v1/backlog/{id}`, as
before, and `tasks/task_events.record` clears a placement the new status
does not match. `board_view` adds the columns and the matching placements
to `GET /v1/sprints/{id}/board` only when the company has a column, so a
company with none gets today's answer. Any member reads the columns; a
Manager adds, renames, orders and removes them (audited
`board_column_added`, `board_column_changed`, `board_column_removed`) and
places cards. Nothing else in the loop reads a column but the binding
resolution, at the claim (I11; a test in `test_workflow_store.py` holds
it). A column a binding names is not removed (409 `column_bound`).

### Elsewhere

`replicas.py` (claims, recovery, one close): [platform](platform.md).
`console_host.py` (the loop's side of a console producer):
[producers](producers.md).

## See also

- The task worker's steps: [the sprint loop](../SPRINT_LOOP.md).
- Settings (`PROMPT_BUDGET`, `MAX_REWORKS`, `DELIVERY_TESTS_ENABLED`, `RUN_WINDOW_RECHECK_SECONDS`): [configuration](../CONFIGURATION.md).
- Design: [segregation of duties](../archive/design/SEGREGATION_OF_DUTIES.md), [project wiki](../archive/design/PROJECT_WIKI.md), [sprint board](../archive/design/SPRINT_BOARD.md).
