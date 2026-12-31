# The learning context

How the company learns from its sprints: procedures kept or reverted by
numbers, the retrospective, the ScrumMaster's triage, the Architect's record
and the project wiki. Read this before changing
`backend/app/services/learning/`; each module's docstring has the detail.

- **Folder:** `backend/app/services/learning/`
- **May import:** [contracts](contracts.md), [platform](platform.md), [tasks](tasks.md), [models](models.md).
- **Interface:** `architect`, `company_standards_measure`, `findings`, `procedures`, `retrospective`, `scrum_master`, `wiki_compile`, `wiki_store`.
- **Modules:** `architect`, `company_standards_measure`, `findings`, `procedures`, `retrospective`, `scrum_master`, `wiki_compile`, `wiki_sources`, `wiki_store`.

## How it works

It reads the task record and asks models through the proxy; it never moves a
task. At sprint close the retrospective summarises the sprint, procedures are
measured and kept or reverted, and the wiki is compiled.

## Rules

- Agents' claims are never the measure. A task counts as verified only by
  the Verifier's verdict.
- A finding's outcome is an observation the platform writes;
  `record_outcome` refuses any other producer.
- A finding's specification hash is computed from its canonical text, never
  read from the file.
- A specification whose cycle was reverted does not start again unless a
  signed-in Manager or Owner of the company asks. An agent, an API token, a
  Viewer or another company's person is refused.
- In the wiki, a person's version is in force and locks the page; a
  compilation then only proposes. An unknown citation is refused.

## Components

### Procedures

`procedures.py`: procedures measured, kept or reverted, and proposed (step 8
of [the sprint loop](../SPRINT_LOOP.md)). `board_metrics` includes
`claim_gap_rate`, the tasks claimed delivered and not verified; `evaluate`
reverts a procedure under which it grew by more than `GAP_TOLERANCE`.
A role's active procedures open its task prompt (`prompt_context`) and their
titles close it (`delivery_checklist`, the prompt section of the same name), so
they are read again just before the agent delivers.
A procedure whose role is `ConflictResolver` is read only by DevOps's
merge-conflict resolution, so the board cannot judge it: the loop's
`worker/resolver_round` keeps or reverts it on the conflict metrics, with the
windows and `GAP_TOLERANCE` read from this module, before `evaluate` runs
(issue #781).
The ScrumMaster's request at the close (the loop's `worker/procedures_round`)
also asks for company standards and work workflow versions in their own
fixed formats; the loop's `workflow_proposals` reads the workflow block with
this module's rules (one request, a `WHY:` claim, a bound per retrospective,
nothing reverted or rejected proposed again), and only an Owner activates it.

### Company standards measured

`company_standards_measure.py` (issue #700, decision 2): the version in force
is flagged to the Owners, never reverted alone, when the blocked share of the
tasks pinned to it, over the two completed sprints after activation, is worse
than the baseline by more than `BLOCKED_TOLERANCE`, or when the share of its
deliveries whose check was `unverifiable` passes the company's tolerance
(default `STANDARDS_UNVERIFIABLE_TOLERANCE`, 0.20, judged over at least
`STANDARDS_MIN_DELIVERIES`, 20). The tolerances live in `procedures.py`, a
protected module. Rework never flags it; a version that only removes or
loosens standards is the Owner's decision. A flag prepares the revert as a
draft (`platform/company_standards_proposals`); only an Owner activates it.
The board's numbers also carry standard findings per delivery
(`tasks/standard_findings`), recorded and never a reason to revert. Beside
the two triggers the measurement records rework per pinned task, the share
of pinned tasks claimed delivered and not verified
(`tasks/progress_snapshot.claim_gap` with the pinned task ids) and each
standard's refutations; `retrospective_section` writes them, labelled as
information that never flags, for the ScrumMaster's request at the close.

### The retrospective and triage

- `retrospective.py`: the lessons in the prompt and the message to the team
  (steps 2 and 7). Board notes it carries forward stay claims. Its numbers
  include the sprint's tool demand (`demand_of`, counted by the pure
  `contracts/tool_demand.count`): unknown tool names asked, final answers that
  were a tool call written as text, refused calls (a fetch to a host not
  allowed, a `run_tests` command not run as asked, a check script that may
  not run, a record outside the turn's scope) and runs that spent their tool
  rounds. It reads only the platform's records (each task run's latest
  verification, the audit turns' `tool_calls`, the system's retry and block
  texts), and the summary shows the line beside the other numbers, labelled as
  observations. The progress snapshot does not seal it.
- `scrum_master.py`: the triage of an escalation (step 6).

### Findings

`findings.py`: the retrospective's findings for the self-improvement loop,
each with its specification, target measure and cycle outcomes. Routes are
read-only; writing an outcome is a service function. Design:
[`rsi-loop.md`](../design/rsi-loop.md).

### The project wiki

`wiki_store.py`, `wiki_sources.py`, `wiki_compile.py`: pages and versions,
citations resolved against the company's records, and the compilation at
sprint close, bounded per sprint and per page. Design:
[`PROJECT_WIKI.md`](../archive/design/PROJECT_WIKI.md).

A person's save, and the acceptance of a proposal, name the text the person
read (`made_from`, the page's `edit_tag`, `none` for a page being created).
When the page says something else by then, nothing is written: 409
`edited_meanwhile`, or `wiki_page_exists` for a new page whose identifier is
taken (issue #1045). Writes of one company's wiki take one lock, so the
compilation sees a person's edit saved while it ran and only proposes.

### The Architect's record

`architect.py`: see [producers](producers.md).

## See also

- How the context was built: [the migration record](../architecture/MIGRATION.md#step-8-learning).
