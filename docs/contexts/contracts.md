# The contracts context

The shapes several contexts exchange, as plain data and pure functions. Read
this before changing `backend/app/services/contracts/`; each module's
docstring has the detail.

- **Folder:** `backend/app/services/contracts/`
- **May import:** no other context.
- **Interface:** every module (`"*"`): the context exists to be shared.
- **Modules:** `board_notes`, `company_limits`, `company_regex`, `company_standards`, `company_standards_drafts`, `conflict_counts`, `conflict_prompt`, `edit_blocks`, `edit_tags`, `emails`, `forge_policy`, `intake_rules`, `language`, `lock_files`, `manifest`, `program_metrics`, `programs`, `protected_paths`, `refusals`, `refusals_settings`, `refusals_workflows`, `roles`, `routine_schedule`, `routine_variables`, `rsi_cycle_record`, `run_window`, `sandbox_report`, `sandbox_schemas`, `specification_text`, `standards_catalogue`, `task_dependencies`, `task_filters`, `task_text`, `text_codes`, `tool_calls`, `tool_demand`, `tool_steps`, `verdict_gaps`, `verdicts`, `wiki`, `wiki_lint`, `wiki_templates`, `workflow_plan`, `workflow_release_plan`, `workflow_validation`, `workflows`.

## Rules

- No I/O, no imports from other contexts, no decisions. A caller reads the
  data (a file, the clock, the test map) and passes it in.
- A stored setting that no longer validates is never applied: it reads as
  the default (`company_limits`, `run_window`, `forge_policy`).
- A company's regular expression is compiled and run only by
  `company_regex.py`, on RE2 with bounded memory, never on Python's `re`.
  Without the binding the pattern is refused; there is no fallback.
- A company's standards file only adds: it never names a catalogue id
  (`STD-…`) and never adds a kind.

## Components

### The role catalogue

`roles.py`: `ROLES` (CamelCase, such as `ScrumMaster`), `canonical` for older
stored spellings (nothing stored is rewritten), `DEVELOPER_ROLES` (the
Developer and the four coding roles, which take the Developer's path),
`FILE_ROLES` (adds QA and the Designer; no longer the tool gate) and
`RESEARCH_ROLES` (the deciding turns that research). `delivers_files` says
whether a role executing a task reads and runs, from `tool_steps`. Agent
roles stay free text on `POST /v1/agents`.

### The tool ceiling of each step

`tool_steps.py` (owner, 2026-11-24): the step sets which tool families a turn
may be offered and the role may only narrow them. `CEILING` maps each step to
its families, `R` read, `W` write, `X` run, `S` research: `execute` R, W, X, S;
`architect_brief` R, S; `qa_review` R; `plan` R; `spec_author` and
`arch_author` R, S; `scrum_decision` R; `documentation` R, W, X, S. `ROLE_DENY` drops families for a role
by catalogue name and is empty by default; `families(step, role)` is the
ceiling minus the deny set, so a role never goes above its step. `record`
gives the step and its families for a run's `tools_offered`, and its
`write_scope` when narrowed. Within W, `write_scope(step, role)` says where a
turn writes: `docs` (documentation paths only, `is_doc_path`: under a `docs`
or `doc` folder, a README, Markdown or reStructuredText) for the
`documentation` step (`STEP_WRITE_SCOPE`; a task whose kind is
`documentation` or `docs` is executed as it, `execution_step`) and for the
TechWriter in any step (`ROLE_WRITE_SCOPE`); like a deny it only narrows, and
a step without W has no scope. `writable(step, role, path)` applies it to one
path. What a family turns into is the [tools](tools.md) context's decision.

### A project's programs and their metrics

`programs.py`: the programs a Manager declares in the stack profile
(`programs`), checked when it is saved and again at each call
(`validate_programs`, `validate_program`): a name, a `kind` (`script`,
`training`, `evaluation`), `code: committed`, the committed `entry` file,
`argv` as fixed plain words (letters, digits, `_ . = : / + -`; no `..`, no
absolute path), typed and bounded `params` (`int`, finite `float`, `bool`,
`enum`, `string` with a regex of at most 64 characters), `metrics` (the stdout
prefix, a `.json` file under `/artifacts`, the tolerance and precision a
person set, thresholds) and `limits`. `render` turns a call's arguments into
one `--<name>=<value>` word each and refuses an unknown parameter, a value
out of bounds and a missing one without a default, naming what is allowed.
`program_metrics.py`: what the platform reads. `parse_lines` reads the
declared prefix's lines from stdout the caller hashed (never stderr), finite
values only, at most 500 (`metrics_truncated`); `parse_file` a metrics file
against its schema; `parse_claims` the `claimed-metric:` lines of an agent's
answer, which stay claims; `provenance` gives `program_output` or
`committed_evaluator`; `supports_quality` is the owner's decision 2: a
`committed_evaluator` metric supports the `low` and `medium` tiers, `high`
needs `platform_scorer` (a later slice), `program_output` never. Design:
[`project-programs-and-screenshots.md`](../design/project-programs-and-screenshots.md).

### The protected paths

`protected_paths.py`: the paths the factory's own sprints may not change
without a person, each pattern with why. `matches` normalises paths, drops
any outside the repository and ignores case, since a match only adds a
review. It decides nothing: the Verifier and the risk tier read it for a
company that hosts the factory ([evidence](evidence.md)), and the Manager
agent refuses a match ([management](management.md)). The list in force is
the running backend's copy, never a company project's. Every pattern needs
an owner in `.github/CODEOWNERS` (`tests/test_protected_paths.py`). Design:
[`rsi-loop.md`](../design/rsi-loop.md), section 3.

### A company's standards file

`company_standards.py`, `company_regex.py`: parse and validate
`.fabrique/standards.toml` (TOML only). File refusals reject the whole file;
a standard's refusals keep the others. The five kinds are closed.
`command_refusal` refuses at import what a standard may never run; the
daemon's command policy and sandbox still apply at run time. Design:
[`COMPANY_STANDARDS.md`](../archive/design/COMPANY_STANDARDS.md).

`company_standards_drafts.py` (issue #700, part 3): the bytes of a draft no
person typed into the repository, then read by the same parser. The
ScrumMaster's `STANDARD … WHY: … END` block is appended to the version in
force (`compose`); `proposal_refusal` drops one that does not parse, adds no
standard or more than one, or adds a `command` (an agent proposes only the
in-backend kinds: NIST SP 800-53 AC-6). `every_delivery_file` writes the
every-delivery commands as `ED-CMD-<n>` command standards with the guards
found at the default branch; one with none is refused
(`command_without_guards`).

### Company settings as data

- `forge_policy.py`: `none`, `fetch`, `publish`; default `none`. The daemon
  keeps the same values. The setting is [platform](platform.md)'s.
- `company_limits.py`: the Developer's limits within fixed floors and
  ceilings. A stored value outside them sets a limit, so `parse` never drops
  it for the deployment's value: it clamps it toward the strict side (every
  limit is lower-is-stricter, `0` is "none" for `max_output_tokens` and
  `sprint_budget_cents`, a malformed value takes the strictest allowed), and
  `adjusted` lists each clamp (issue #925).
- `run_window.py`: a run window over IANA zones, never fixed offsets, with
  presets and holidays passed in. The gate is [loop](loop.md)'s.
- `language.py`: the line asking agents to write a person's prose in the
  company's language while code and parsed markers stay in English.
- `emails.py`: the one rule for comparing addresses (strip, lower-case).

### Merge-conflict counts

`conflict_counts.py` (issue #781): the conflict metrics computed from a
company's integration rows (conflicts per sprint, the share resolved without
a person, DevOps's attempts, committed resolutions held or reverted), and
`agent_shares`, the numbers a resolver procedure is judged on. Pure: the
caller reads the rows. `release/conflict_metrics` serves them, and the loop's
`worker/resolver_round` keeps or reverts a `ConflictResolver` procedure on
them (`roles.CONFLICT_RESOLVER`, a procedure role, not an agent's).

`lock_files.py` (issue #1014): which conflicted files are dependency lock
files, never put to an agent, and the reading of what the daemon says of each
(kept equal to `vscode-daemon/lock_files.py` by a test).

`conflict_prompt.py` (issue #781): DevOps's merge-conflict prompt (each
conflict region's OURS, BASE and THEIRS, the tasks' titles and the company's
resolver procedures first), the reading of its answer (each file's region
texts in order and the lines it names as dropped, or why the answer cannot
be used, never a partial answer), the note's `claim` and, apart, `observed`
parts, and `status_of` (`committed` only with the daemon's commit). Pure:
`release/conflict_resolution` asks it at the sprint's integration, and
`loop/task_branch_resolution` on a task's own branch (`TASK_SIDES`).

### A routine's schedule

`routine_schedule.py`: when a routine runs, `{"every": "day" | "week", "at":
"HH:MM", "timezone", "weekday"}`: a time on the company's clock, never an
interval from the last run. `next_after` is the first occurrence strictly
after a moment, so occurrences missed while the backend was down collapse
into one.

### A routine's variables

`routine_variables.py`: the inputs a routine declares (`name`, `label`,
`default`, `required`, `options`) and writes as `{{name}}` in its
description. `resolve` takes given values over defaults and refuses a missing
required value, a value outside its options or an undeclared name; `render`
fills the text in one pass, never expanding a value again;
`check_placeholders` refuses an undeclared `{{name}}` when the routine is
written.

### The self-improvement records

- `specification_text.py`: a specification's canonical text and sha256, the
  key a finding is stored under.
- `rsi_cycle_record.py`: the cycle record's shape, checked against
  `scripts/rsi/cycle_record.py` by a parity test. Shapes only; the backend
  recomputes every kept file's hash.

### Delivery and run shapes

- `edit_tags.py`: which text a form's save was made from, so a second person's
  save is refused instead of replacing the first's, and which one an approval
  read ([planning](planning.md), [learning](learning.md)).
- `manifest.py` (`parse_file_manifest`), `edit_blocks.py` (SEARCH/REPLACE):
  step 3 of [the sprint loop](../SPRINT_LOOP.md). `close_unterminated_block`
  settles a fence the reply left open: a file block the reply was cut off in
  is dropped with a note naming the file, never closed and written as the
  whole file; any other open fence is closed.
- `verdict_gaps.py` (issue #997): what a verdict did not check, as stable
  codes, and what it rests on, read from the recorded checks; the
  `nothing_to_check` field and how a text words an empty pass. It decides no
  outcome ([evidence](evidence.md)).
- `text_codes.py`: the platform's own stored texts (a hold's reason, a gate's
  send-back, a system note) as stable codes with their parameters, beside the
  English sentence. `say` gives a `CodedText`, the same `str` with its code;
  `task_events.record` stores `message_key`, `message_params` and
  `message_quote` (what the sentence quotes, never reworded), and
  `agent_messages.body_code` and `sprints.pause_code` hold the same for a
  message between roles and a sprint's pause reason. A quote that is itself a
  sentence of the platform (a check's observation a gate quotes) keeps its own
  code in `message_quote_code`. Add a code,
  never rename one: stored records name them
  ([the i18n rule](frontend.md#the-i18n-rule)).
- `refusals.py`: why the API refused a request a person can make on a page, as
  stable codes. `say` fills in the code's one English sentence and gives a
  `Refusal`, the `str` that `detail` always was; the answer carries `code` and
  `params` beside it ([platform](platform.md), Refused requests). A code and
  its parameters say no more than the sentence. `of(exc)` keeps the code where
  `str(exc)` would lose it; `body` says one inside an object `detail`. A
  parameter may be another refusal or a list. Never rename a code. The
  settings' sentences are in `refusals_settings.py`, the workflows' and the
  reviews' in `refusals_workflows.py`.
- `verdicts.py`, `tool_calls.py`, `sandbox_report.py`,
  `task_dependencies.py`: shared shapes of a run and a task.
- `tool_demand.py`: the sprint's tool demand counted from tool-call
  observations, runs' loop records and the system's texts (unknown tools,
  tool calls typed as text, refused calls, spent rounds), pure, for the
  retrospective ([learning](learning.md)).
- `sandbox_schemas.py`: the pydantic shapes `workspace/sandbox_manager.py`
  exchanges with the sandbox.
- `standards_catalogue.py`: the quality standards ([evidence](evidence.md)).

### Feature syntaxes

- `wiki.py`, `wiki_lint.py`, `wiki_templates.py`: the project wiki's
  syntax, lint rules and templates ([`PROJECT_WIKI.md`](../archive/design/PROJECT_WIKI.md)).
- `board_notes.py`: the sprint board's note format ([`SPRINT_BOARD.md`](../archive/design/SPRINT_BOARD.md)).
- `intake_rules.py`: the intake queue's statuses and transitions
  ([planning](planning.md#the-intake-queue)).
- `task_filters.py`: the task filter's allowlist and bounds
  ([`SAVED_VIEWS.md`](../archive/design/SAVED_VIEWS.md)).
- `task_text.py`: the one limit on a task's description (10 000
  characters) for the planners, the test-task templates and a Manager's edit.

### Workflows as data

`workflows.py`, `workflow_validation.py` (issue #829,
[`WORKFLOWS.md`](../WORKFLOWS.md), slice 1): a workflow is a versioned DAG
of typed steps, JSON with a `name`, a `version`, a `lifecycle` (`work`,
`after_done`, `sprint_close`), an optional `applies_to` kind and its `steps`
(`key`, `type`, `after`, `config`). `STEP_TYPES` is the closed list
(`produce`, `run_tests`, `verify`, `review`, `approve`, `integrate`,
`publish`, `notify`), each with what it consumes and produces and whether
each item is a claim, an observation, a decision or a record; only `verify`
writes a `Verification`, and there is no script or custom type.
`definition_sha256` is the backend's own hash of the canonical JSON, the one
a run pins. `ready_sets` orders the steps and returns the ones that never
become ready; `find_cycle` names a cycle's path. `terminal_guard` is the
implicit `close` no definition can place: it refuses `done` without a
`verified` Verification, waits for a review the workflow has, and asks a
person for every hold reason it is given. `builtin_for` gives the built-ins,
equal to today's loop: `fabrique.default` (produce by the assignee,
`run_tests` while delivery tests run, `verify`, QA's `review`, `approve`
when the guard says so), `fabrique.acceptance_tests` (its criteria only
need to run) and `fabrique.sprint_close` (`integrate`, then `publish`); an after-done point
runs nothing. They carry no `limits`, so the company's settings apply.
`workflow_validation.validate` returns every refusal by name (§4: the shape,
the closed list per lifecycle, the config each type allows, `after`
references, budgets within the ceiling of 5, a cycle, the required steps,
`verify` after every `produce` with only `run_tests` between, no two
unordered steps sharing the worktree with a writer) and adds `run_tests`
back while delivery tests run. `workflow_plan.plan` (slice 3) says whether
the task worker runs a work definition as written: its steps in ready-set
order, which must follow the worker's stages, whether it has a review, and
each part the engine cannot run yet by name with the slice of §7 that
brings it. Since slice 5 it also returns the `reviews` in order (several,
each by a catalogue role) and the `approve` step's `when` and `approver`
(`approvers`: `person_only` or a subset of the accept rules), and the
validator refuses two reviews by one role (`review_role_duplicate`).
`workflow_release_plan.plan` (slice 8, which `workflow_plan.plan` hands
after-done and sprint-close definitions to) plans `publish` and `notify`
after done and `integrate`, `publish` and `notify` at the sprint's close,
each step with the steps it waits for, and names what the engine refuses;
`ready` gives the steps whose predecessors finished. From Aixle Flow
(Apache 2.0), read as data only.

## See also

- How the context was built: [the migration record](../architecture/MIGRATION.md#step-1-contracts).
