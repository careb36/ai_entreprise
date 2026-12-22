# The sprint loop: data flow for a sprint

What happens from `POST /v1/start_sprint` to the close of a sprint, step by step. Moved whole from `CLAUDE.md`, whose index is [here](../CLAUDE.md). The steps are run by the [loop](contexts/loop.md) context; they also describe the [evidence](contexts/evidence.md) (steps 4 to 6), the [learning](contexts/learning.md) context (steps 6 to 8), the [tasks](contexts/tasks.md) record and the [producers](contexts/producers.md) (step 9).

## Data Flow for a Sprint

Tasks are executed by the **task worker**, split by stage into `backend/app/services/loop/worker/` (ADR 0014): `intake` (the consumer, the claim, queue markers, dispatch) and `task_run` (one claimed task up to QA's handoff), `prompt`, `execute`, `deliver`, `record`, `review` (with `qa_review` and `quality_gate`), `close` (with `procedures_round`), `messages` and the shared `board_writes`; `services/loop/task_worker.py` is the facade that re-exports them (`process_backlog_tasks`, the `engine`), and `services/task_worker.py` a shim of it;
the LangGraph graph is only an optional kickoff conversation.

0. Before the sprint exists, `POST /v1/plan_sprint` asks the PO for a plan
   (`services/planning/sprint_planner.py`). The PO may first read the project
   with the read-only workspace tools for `PLANNING_TOOL_ROUNDS` rounds
   (`services/planning/planning_reads.py`; each call an observation on its
   turn, the plan's `planning_reads`; without a daemon or project path, one
   plain call). With the reads the PO checks first what is already done and
   plans tasks only for what is missing: its `already_done_claim` stays apart
   from the files it read (`already_done_observed`, with the daemon's sha256,
   a claimed path it did not read flagged), and a plan with every part
   claimed done is one QA task that verifies it with the tests
   (`services/planning/already_done.py`); the plan from an approved
   specification reads and checks the same way. The objective the person wrote is
   never cut: the plan carries it whole as `objective`, apart from the
   model's one-line `goal`, and `start_sprint` stores it as
   `Sprint.objective` (TEXT, migration `0056`). When the planner's model does
   not answer usably (no model, an error or timeout, an answer that is not a
   plan, too few tasks), the plan is made without it (`sprint_fallbacks`):
   its goal is the objective whole, the PO's task cites it whole, and when
   the objective lists explicit items (Markdown headings or a numbered list,
   read without a model by `objective_text`), each item is a task whose
   description is the item's text as written; items beyond the scope are
   named in `unplanned_items`, never dropped. The backend records the
   fallback with the reason it observed (`planner_fallback` in the audit
   log, `services/planning/planner_fallback.py`) and returns its `plan_id`;
   the plan preview says "the planner's model did not answer; this is a
   generic plan" with a "Retry planning" button. `start_sprint` with that
   `plan_id` reads the backend's own row back and records it on the sprint
   (`sprint:<id>:planning`); the board shows the note, the objective whole on
   demand, and, for a Manager, "Retry planning", which opens the planner
   with the objective. A `plan_id` the backend did not record (or another
   company's) records nothing.
   Every plan's last step is `services/planning/task_size.py` (issue #782):
   a task whose title and description name more than 8 file paths is split
   by folder into parts that each name their own files, the dependencies
   remapped, within the scope's task limit; without room it is kept whole
   with `oversized`. Then `services/planning/file_overlap.py` (issue #781):
   when two tasks name a common file, the later one waits for the earlier
   one (never closing a cycle, never reordering the acceptance-test or
   changelog tasks), or, when the file is incidental to one of them (rule
   `incidental-overlap`: at least four files, the shared ones a quarter or
   less), the file is given to the other task and the first reads it, with no
   wait; either way with `overlap` (the decision and the rule) and a note.
1. `POST /v1/start_sprint` writes the sprint with its team (`services/planning/sprint_team.py`; or `POST /v1/init_company` Sprint 0, which with `start_now: false` stays `planned` until `POST /v1/sprints/{id}/start`, and which a folder the daemon observes to be a repository with code does not get at all unless the request asks — `services/loop/foundation_setup.py`, retrospective F8), one `BacklogItem` per task and one
   outbox event per task on `task.assign`; the outbox processor stores them in the
   JetStream stream `FABRIQUE_TASKS` (an outbox row completes only once stored).
   The review cycle also queues every `todo` task that can start, once per
   cooldown; a task queued by both runs once, since only one message claims it.
2. The task worker consumes `task.assign` as the durable consumer `task-worker`,
   so assignments published while it was down are processed when it starts.
   When no workspace daemon was heard within the offline window and NATS
   answers "no responders", it does not claim the task: the sprint pauses
   with the reason (start the daemon with `./scripts/start-daemon.sh`, then
   resume), the task stays `todo` and no rework is counted; a run whose
   workspace tool calls were all answered "no responders" is discarded the
   same way instead of going to review (`services/loop/daemon_gate.py`). It
   loads the item and the assigned agent
   (empty model → role default from `services/models/model_factory.py`) and calls the LLM proxy.
   Before each attempt `services/loop/task_routing.py` estimates the task's
   difficulty from its plan (`services/models/difficulty.py`: criteria
   covered, the approved architecture's modules and files for them,
   dependencies, the attempt, the rework requests and send-backs on its
   board; a score 1..5 in a band `low`/`medium`/`high`, with its inputs and
   weights), and, when the company or the deployment has a routing policy
   (`services/models/routing_policy.py`, `AGENT_MODEL_POLICY`) and no person
   chose the agent's model, requests the band's model instead of the role
   default. The estimate and the routing (`{policy, source, band, requested,
   chosen, reason}`) are stored on the task as an `estimated` event and on
   the run's evidence as `difficulty` and `routing`, beside the model the
   proxy reports serving (`AgentRun.model`, the observation); the request is
   never recorded as the served model. No policy: the role default, as before.
   Before a design-sensitive, reworked or hard task the Architect writes a
   brief for the prompt (`_consult_architect`). It may first read the project
   with the workspace's read tools alone (list, read, search, find_file on the
   task's root; no edit, move, delete or test run) for at most
   `ARCHITECT_TOOL_ROUNDS` rounds, each call an observation on its turn in
   `audit_log`, then answers within `BRIEF_MAX_TOKENS`. A tool call typed as
   text is no brief; without the daemon it is one plain call
   (`services/loop/worker/architect_brief.py`). Beside those tools it gets the
   record tools, `board__task` and `board__evidence` (the task's history and
   its runs' checks, read-only, scoped to the task and its dependencies;
   `services/loop/worker/board_record.py`), and so does the Developer's turn
   on a rework, beside its own tools.
   With the company's Git workflow on, before the first turn the worker asks
   the daemon for the task's worktree (`workspace.git.prepare` when every
   daemon announces that subject, else `workspace.console.prepare` with
   `private_git: false`: branch `fabrique/task-<id>` from the base, the done
   prerequisites merged, put back at its head) and every tool of the attempt
   (reads, the repository map, edits, move, delete, rename and folder
   deletion, `run_tests`) runs there, from the first attempt; the person's
   checkout is never written and the delivery commits in that same worktree.
   Only when every daemon announces one of the two; otherwise a first attempt
   reads the person's checkout without the write tools, as before. The
   daemon's reply, with the subject asked, is kept as
   `tools_offered.task_worktree`
   ([design](design/first-attempt-in-task-worktree.md)).
   The prompt asks for every file as a fenced block with `path=<relative path>`;
   on rework it also carries the pending `NEEDS WORK:` feedback. It also carries
   the **Project wiki**: the company's pages in force (not stale, not proposed)
   for the task's modules and concepts, then the decisions in force and the
   glossary, within `WIKI_MAX_CHARS`, each statement with its citations and
   called a claim (`services/loop/worker/wiki_section.py`,
   [design](archive/design/PROJECT_WIKI.md)); only when no module or concept page
   applies, the company's past decisions from vector memory (scoped by
   `company_id`), and
   **Lessons from Recent Sprints**: the retrospective counts and the review
   requests from the company's last two completed sprints, read from the board
   (`_load_recent_lessons`), and the **Company Procedures** in force for the
   agent's role (QA's go into its review prompt). It also carries the
   **Sprint board**: the notes the sprint's other tasks left that concern
   this one (by the files, modules and requirements it touches; active ones
   only, newest first, within `SPRINT_BOARD_MAX_CHARS`), each a claim with
   what the Verifier's records observed beside the files it names, and how
   to write a note (`services/loop/worker/sprint_notes.py`,
   [design](archive/design/SPRINT_BOARD.md)).
   After the standards and procedures come the **Project instructions**: the
   project's own `AGENTS.md` / `CLAUDE.md` files (and `.local` overlays) from
   the root down to the folders the task names, read by the daemon within
   `PROJECT_INSTRUCTIONS_MAX_BYTES`, framed as the project owner's guidance
   that never overrides La Fabrique's rules and is never evidence
   (`services/loop/worker/project_instructions.py`); the Architect's
   consultation and QA's review get them too. Before the task, one line
   gives today's UTC date from the backend's clock
   (`services/loop/worker/today.py`).
   The tools follow the step, not the role (`services/contracts/tool_steps.py`):
   an execution turn of any role (a TechWriter, SecOps, Architect or PO task
   too) reads the project, runs the folder's tests and committed scripts,
   researches registries and advisories, and edits where edits may go; a
   role's profile may only drop families. A TechWriter, or a task whose kind
   is documentation (the `documentation` step), writes documentation only,
   with the edit tools and in the answer's own blocks alike (`write_scope`).
   The run's `tools_offered` records the `step`, its `families` and any
   `write_scope` beside the tools offered and withheld.
   With tools, the call is the bounded tool loop
   ([tools](contexts/tools.md)): the run's evidence records `rounds_used`,
   `rounds_max` and `rounds_exhausted`, and a final answer that is only a tool
   call written as text is no deliverable. The first time, the task is queued
   again once (a `retried` event, "Final answer was a tool call written as
   text, queued again with a fresh tool budget"), and its next attempt opens
   a new toolbox; a second time it is blocked with the reason ("the model's
   last answer was a tool call written as text; the tool budget had run out
   (again, after one retry with a fresh tool budget)";
   `services/loop/worker/intake.py`, `requeue_after_transient_failure`).
3. `parse_file_manifest` (`services/contracts/manifest.py`) turns the answer into files, and only those (an answer without `path=` blocks or tool edits writes nothing and is text for QA; a block marked `edit`
   carries SEARCH/REPLACE edits instead, `services/contracts/edit_blocks.py`; the daemon
   applies them exactly and writes a `.py` or `.json` file only if it still
   parses, `vscode-daemon/file_edits.py`). A file the edit tool emptied and
   deleted (`workspace__delete`), or the old path of a renamed one
   (`workspace__rename`), travels as a `delete` entry with the hash the
   daemon reported, and the daemon removes it only while it still holds those
   bytes; a folder that existed before the session and that the edit tool
   emptied and deleted (`workspace__delete_folder`) travels last as a
   `delete_folder` entry, removed only while it is an empty real folder
   ([design](design/move-and-delete-files.md)). The worker sends them to the
   VS Code daemon with a NATS **request** on `workspace.generate`, targeting the
   company's project (`ProjectDiscovery.project_path`, recorded at company
   creation or in Settings > Project folder; a company without one starts no
   sprint, `services/loop/preconditions.py`). The daemon replies per file with the
   sha256 of the bytes it read back from disk. If no daemon answers, the files are
   queued on `workspace.deliver` (JetStream), the run is recorded as waiting for
   that job and the review loop holds the task; when a daemon connects it writes
   them and reports on `workspace.delivered`, and the run is re-verified against
   the hashes the backend recorded (`_on_delivery_result`). With the Git
   workflow, once the delivery is on its task branch, the daemon is asked in
   the background whether that branch would conflict with each other task
   branch of the sprint (`workspace.git.overlap`, `git merge-tree`); each
   conflict is an observation on both tasks' timelines
   (`services/loop/branch_overlap.py`, issue #781), never a verdict. Once
   one of the two is done, the other's next attempt starts from a worktree
   into which the daemon merged the done task's branch (`update_from`;
   merge, never rebase; a conflict resolved by rule, a lock file regenerated
   by its package manager in the sandbox (issue #1014), by a verified rerere
   replay, or by DevOps region by region on the task's branch with the
   daemon's checks, `services/loop/task_branch_resolution.py`, else aborted
   with nothing written), recorded on its timeline.
4. Optionally (`DELIVERY_TESTS_ENABLED`) the daemon runs the project's tests via
   `workspace.execute` and returns the exit status. Before them, the project's
   own fixer (ESLint or Ruff, when the project declares it) runs on the files
   the delivery wrote, and what it changed is committed apart as the
   platform's commit (`services/loop/delivery_autofix.py`). In a repository with a
   profile per folder it also runs the suites of the folders the daemon saw
   the delivery write in and the company's every-delivery commands
   (`services/loop/delivery_suites.py`), then the lint and type check of each
   place the delivery wrote in (`services/loop/delivery_static.py`, judged only
   on the files it changed), each judged by `required_commands`. In a sprint planned from a
   specification, the plan puts a **test-writing task per requirement**
   (`BacklogItem.kind == "acceptance_tests"`, assigned to QA) before the
   implementation tasks, which depend on it: one test per acceptance criterion,
   named after its id (`REQ-1.2` → `test_req_1_2_…`), importing the code under
   test inside the test so a missing module fails that test and not the file.
   `services/evidence/acceptance.py` reads the runner's per-test lines back into
   criterion ids (`pass`, `fail`, `missing`; an observation, from the daemon's
   output) and the Verifier records them as `criteria_tests`: for the test task,
   every criterion must have run (failing is expected); for an implementation
   task, its own criteria must pass. When it refutes, the observation — and so
   the task's comment and its block reason — leads with the failing tests the
   output named (at most 20, then how many it left out) and the per-criterion
   results, and only then the end of the output (finding F6 of the self-hosting
   retrospective). `tests_run` excuses only the failing
   acceptance tests of criteria whose implementation is not done yet, never
   another failure; an implementation task that writes an acceptance test file
   is refuted (`acceptance_tests_untouched`) and sent back. Before its tests
   run, `acceptance.guard_test_files` asks the daemon for the sha256 of the
   acceptance test files on disk (`workspace.hash`) against what QA's delivery
   wrote; a file that differs or is missing is restored from QA's deliverable
   (`AgentRun.artifact_text`, parsed again) and the delivery refuted, so no
   criterion is judged against a weakened test. Under the Git workflow the
   task's branch holds only its base and the done tasks it depends on: the
   guarded files are its lineage's (`acceptance.branch_lineage`), a sibling
   task's test file is guarded only when it is on the branch's disk, one that
   is not is recorded in `acceptance.not_on_branch` and neither restored nor
   run, and one the branch holds in the base's earlier version, which the
   delivery did not write (the daemon's report of its writes and tool edits),
   is recorded in `acceptance.base_version`, never restored and never an edit
   (run 2 of the self-hosting owner action refuted a task that never touched
   it), and the sprint's integration runs the whole suite (#329
   retrospective). `services/evidence/criteria_tests.py`
   holds the reading of the runner's output and the two checks. The same
   output is read for tests named after an OWASP WSTG test
   (`test_wstg_athz_02_…`, `services/evidence/wstg_tests.py`, issue #539):
   the Verifier's `wstg_tests` check records them as items the project's
   WSTG checklist reads, and never changes the verdict. A criterion
   is `verified` only from the most recent verification across the tasks
   covering it, and only when that run's whole verdict is verified.
   The PO's and the Architect's calls to the proxy (`spec_author`,
   `arch_author`, `spec_planning`) are `prepare`d with the request's session
   and run in a thread as plain values (`draft_from`, `plan_from`): a session
   never crosses a thread. In that thread they may read the project with the
   read-only workspace tools (the drafts beside their research tools; the
   plan from a specification with the already-done check,
   `services/planning/planning_reads.py`), each round an audit turn. The Developer's
   prompt names the test files and test names to make pass
   (`acceptance.section`), the specification's coverage says per criterion
   `verified` (its test passed in an observed run of an implementation task)
   with `last_result`, the publication's description carries how many criteria
   are verified, and `history_check.py` refuses a criterion marked passed with
   no observed test run.
5. The deliverable is ingested as an `AgentRun` (`producer: le-fabrique-task-worker`,
   `external_ref: task-<id>`) and verified deterministically (`files_written`,
   `tests_run`, …). Claims (declared files, the agent's summary) and observations
   (daemon reports) are kept apart; the board and Glassroom show the verdict.
   `verified` needs at least one check that rests on such an observation
   (`services/evidence/verdict_basis.py`): an answer with no file and no command
   run is `unverifiable`, and QA reviews it as before.
   A delivery that writes a changelog fragment (`changelog.d/<issue>-<slug>.md`)
   is also held to its diff (`changelog_matches_diff`,
   `services/evidence/changelog_diff.py`): the loop records the daemon's diff of
   the delivery's commit against the merge base, the fragment at that commit
   and the cited files at the merge base (`services/loop/changelog_observe.py`).
   A cited path the diff did not change, a name under `Added` the base already
   has, or an issue other than the one the sprint's objective names refutes,
   and the gate sends it back before QA; what cannot be compared is
   unverifiable and raises the risk tier to high. The writer's prompt tells it
   to read `workspace__git` `changed` and `diff` first, and the PO's changelog
   task always depends on every other task of the sprint
   (`planning/changelog_order.py`). Sprint 8's fragment, which claimed a flag
   the base already had, is the regression case.
6. The review loop sends a refuted/unconfirmed delivery or a failed test run back
   for rework without asking an LLM; otherwise QA reviews, and only an explicit
   `APPROVED:` closes the task. Under a company's active work workflow, pinned
   on the task when it started and re-checked by its sha256 before every use
   (`services/loop/workflow_engine.py`, [design](WORKFLOWS.md#73-what-slice-3-built)),
   an approval closes only a `verified` delivery, and a workflow without review
   closes a verified delivery as `closed_on_evidence` or holds it for a person;
   with none active this step is exactly as written here. A test run that found no tests (pytest exit 5,
   exit 4 for a path that does not exist, jest's or vitest's "no tests found";
   `services/evidence/test_collection.py`) is not a failed test run: `tests_run`
   is unverifiable with the reason "the test command found no tests at <path>",
   the gate names it `test command found no tests`, and the task is blocked for
   a person with no rework spent and no retry; once every delivery of the
   sprint is held for it, the sprint pauses with the reason
   (`services/loop/platform_hold.py`), as for an absent daemon. The Verifier also records a `risk_tier` check
   (`services/evidence/risk.py`: high for authentication, secrets, payments or the CI
   pipeline, medium for shell scripts, migrations, dependency manifests or
   container files, from the paths the daemon wrote and the producer declared;
   an area's words never mark prose, `.md`, `.mdx`, `.rst` or `.txt`;
   a producer may raise it with a reason, never lower it). An approved task
   whose tier is high waits for a person at every autonomy level, level 3
   included: the inbox lists it with `risk_hold`, a Manager accepts it (marks
   it done) or sends it back, and it counts neither as blocked in the
   procedures' numbers nor as a task to carry over on the company's own. Before any of that, the text checks on the
   deliverable (length, sections, balanced fences — `_validate_minimum_deliverable`)
   send it back with the reason as `Quality gate`. Every send-back, the
   quality gate's, the delivery gate's and QA's, counts against one budget per
   task, `MAX_REWORKS` (default 3, issue #766; a person's send-back resets
   it); when it is spent the task is blocked and escalated to the
   ScrumMaster. A rework asks the agent to change only what the problem
   needs on the task branch, never every file in full. QA is shown the
   Verifier's checks and the end of the test output beside the branch
   (`worker/review_evidence`), and before its verdict it may read the
   delivery itself: the read-only workspace tools (list, read, search,
   find_file) on the folder the verification recorded, for
   `QA_REVIEW_TOOL_ROUNDS` rounds (default 3), each call an observation on its
   turn (`worker/qa_review_reads`), and the record tools beside them. The verdict's form and parser do not
   change; without a recorded delivery or a daemon the review is one call. A sprint closes when every task is settled: done, or blocked
   until a person acts (nothing the worker retries, re-reviews or an operator
   froze). Blocked tasks stay on the board, appear in the retrospective and
   count in the procedures' `blocked_rate`; approvals close the sprint on the
   spot, and each review cycle (every `REVIEW_CYCLE_SECONDS`, 30) closes every active sprint
   that has settled, whether its last open task got blocked or a person moved
   it to Done or Discarded on the board. A sprint that settles with no task
   done and at least one blocked completes too, so its retrospective and
   procedures round run, and the close says that nothing was done
   (`sprint_close.nothing_done_note`, in the close's Glassroom status; issue
   #788). A sprint the worker paused for it before (issue #766) keeps its
   reason until a person resumes it. A paused, planned or cancelled sprint is
   not closed.
   `GET /v1/inbox` (Viewer, `routers/inbox.py`) lists what the company needs a
   person for: the tasks blocked until someone acts (not the ones the worker
   still retries or re-reviews), the procedure proposals waiting and how many
   runs of other producers nobody decided on (the company's own task worker
   and kickoff runs, `IN_HOUSE_PRODUCERS`, are decided by the review loop;
   `GET /v1/agent_runs?exclude_in_house=true` lists the rest; with
   `REVIEWER_AGENT_ENABLED` the Reviewer agent suggests a decision on each,
   kept on the run apart from the approval). For an Owner it also lists `owner_actions`, the steps she can run from the app (`routers/owner_actions.py`, [design](design/owner-actions.md)), and a blocked task whose text names one carries `owner_action`; neither counts in `total`. The Review page shows them (a Manager can send a
   blocked task back to work, with how earlier second attempts went beside them) and the navigation counts them. A blocked task
   can also get another attempt in the next sprint (`services/loop/carry_over.py`):
   `POST /v1/start_sprint` takes `carry_over_ids` (counted in the scope), the
   "Plan a sprint" form offers them (with how earlier second attempts went,
   from the sprint list's `second_attempts`), a Manager moves one from the board into an
   open sprint or a new one (`POST /v1/backlog/{id}/carry_over`, `services/loop/board_moves.py`),
   and with `autonomy_level` 3 the follow-up
   sprint carries the closed sprint's blocked tasks on its own, once each. The
   new task carries what blocked the old one (a `Previous attempt` prompt
   section); the old one is marked and leaves the inbox, and the two are
   linked by a confirmed `relates_to` relation (`services/tasks/relations.py`,
   `rule:carry_over`; information only, never a dependency). The escalation gets
   an answer (`services/learning/scrum_master.py`): the ScrumMaster reads what blocked
   the task, the rework asked for and how the company's second attempts went
   (`track_record`: done out of carried, with and without its brief, counted
   from the boards of completed sprints, the same numbers the Sprints page
   shows) and decides, in a fixed `DECISION … END`
   format a parser checks, between another attempt with a brief for it or
   leaving it to a person. Before it decides it may read the task's files
   with the read-only workspace tools for `SCRUM_TRIAGE_TOOL_ROUNDS` rounds
   (`services/loop/worker/triage_reads.py`; each call an observation on its
   turn; without a daemon or root, one plain call). The decision is a `decision` message that names
   the escalation it answers (written by the worker, not the model), a claim: the
   inbox shows it as `triage`, the brief travels with the carried task into
   its prompt (and into QA's review prompt, so the second attempt is judged
   against the same context), and a task left for a person is not carried
   over on the company's own (a person still can). No usable answer keeps
   the default.
   Every question to the ScrumMaster (the triage, the procedure proposals)
   goes through `scrum_master.ask`, and every count of rework requests
   (the sprint list, the procedures' numbers) through
   `board.rework_request_count`.
7. Each hand-over between roles is also recorded as an `AgentMessage`
   (`agent_messages`), the company's conversation:
   - the Developer's question to the Architect and its answer (the Architect
     is told how tasks went after its earlier briefs, counted from the boards);
   - the handoff to QA, listing the declared files (none when the delivery
     gate, run at handoff, sends a refuted delivery straight back);
   - QA's decision or rework request, and the Verifier's;
   - escalations to the ScrumMaster when a task is blocked;
   - the ScrumMaster's retrospective to the team when a sprint closes, with
     the sprint's tool demand (unknown tool names, tool calls typed as text,
     refused calls, spent rounds) counted from the platform's records.

   Messages are claims: comments still drive the review loop, and the evidence
   decides. So are the **sprint board's notes**: after a delivery is recorded,
   its `NOTE kind=… files=…` … `END` blocks become notes of the sprint
   (`sprint_notes.record_from_delivery`), each a `board_note` event with its
   author; a person adds one or marks one wrong on the Board notes tab. `GET /v1/messages` (Viewer; filters `sprint_id`, `backlog_item_id`,
   `kind`) feeds the sprint's Conversation tab and the task page.
8. When a sprint closes, each task's observed effort is read from its own
   records (tokens the proxy reported, claimed to done, rework, review
   failures, files the daemon wrote) and stored as an `effort_observed` event,
   the side the difficulty estimate is scored against
   (`services/models/effort.py`, `services/models/calibration.py`, issue
   #534; [models](contexts/models.md)). Then procedures are measured and proposed
   (`services/learning/procedures.py`):
   - Each active procedure with two completed sprints since its adoption is
     kept, or reverted if rework per task or the share of blocked tasks got
     clearly worse. A reverted procedure brings back the version it replaced.
   - After a sprint with rework or blocked tasks, the ScrumMaster proposes up to
     two procedures in a fixed `PROCEDURE … END` format; anything else is
     ignored. With `autonomy_level` 3 a proposal is adopted at once; otherwise
     a Manager adopts or rejects it (`/v1/procedures`, the Procedures page).
     The ScrumMaster is shown what earlier procedures did (kept, reverted or
     unmeasured with the board's numbers, or rejected by a person;
     `procedures.history_prompt`), and a proposal with the same text as one
     reverted or rejected is dropped (`propose(skip_failed=True)`); a Manager
     writing a procedure can still bring one back.
   - Adoption records the numbers of the last two completed sprints as the
     baseline. Outcomes and proposals are posted to the team as `proposal`
     messages. The numbers decide, never a model.
   - Then the **project wiki** (`services/loop/wiki_close.py`,
     [design](archive/design/PROJECT_WIKI.md)): the TechWriter (else the ScrumMaster)
     updates the pages the sprint's verified runs touched, at most
     `WIKI_COMPILE_MAX_PAGES`, from the runs and the files the daemon observed
     them write, the retrospective and the board's active notes, in the
     project's language; every citation is resolved against the records (an
     unknown one rejects the page; an uncited statement, or a person's edit in
     force, makes the version a proposal). The decisions page is written from
     the approved architecture without a model. The deterministic lint then
     marks pages `stale` (a cited file missing or changed, the module changed by
     a later verified run, two pages contradicting each other on a fact), and,
     with the company's setting on, the compiled pages go to `docs/wiki/`
     through the daemon. A failure is recorded (`wiki_compiled`) and never stops
     the close.
9. With `AGENT_GRAPH_ENABLED=true`, `agent_worker` also runs the graph kickoff for
   the sprint; its transcript is ingested as an `AgentRun` (`le-fabrique-graph`).
   A failed kickoff never blocks the sprint.
10. Engram events go to Neo4j for episodic memory; embeddings to pgvector for RAG.
