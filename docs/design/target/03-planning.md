# 03. Planning: tasks a machine can check

Part of the [target architecture](README.md). Owner context: `planning`
(with `tasks` for the record and `evidence` for the checks' meaning).

## Problem

A task today is `title` (80 chars), `description` (500 chars, "2-4 sentences
… acceptance criteria"), `priority` and `assignee`
(`services/planning/sprint_prompts.py:58`, `sprint_planner.py:313-326`).
Nothing in it can be executed. What "done" means is prose that a model reads
and another model judges. In sprint 3:

- Task 18 ("Add changelog fragments and validate architecture/size scripts")
  had no runnable check, was assigned first to the Architect, who has no
  shell, and was sent back 9 times; the agent invented
  `scripts/validate_architecture.py`, a copy of the existing
  `scripts/check_architecture.py`.
- An off-team assignee becomes "PO" and is then refitted to the first
  developer role (`sprint_team.fit_tasks`, `sprint_team.py:178-189`): the
  role is never checked against what the task needs.

Only sprints planned from a specification get acceptance-test tasks
(`services/evidence/acceptance.py:98`), and their tests run only when
`DELIVERY_TESTS_ENABLED` is on, which it was not.

## The task contract

Every task the platform runs carries, besides today's fields:

```jsonc
{
  "title": "Reject API tokens in the SSO flow",
  "description": "…",
  "priority": "high",
  "profile": "Developer",            // was `assignee` for roles; a person stays `assignee`
  "kind": "code",                     // code | acceptance_tests | docs | data | ml | ops | research
  "capabilities": ["edit", "shell", "tests"],
  "checks": [
    {"id": "C1", "type": "test",    "ref": "backend/tests/test_sso_tokens.py::test_api_token_refused",
     "status": "to_write"},           // written by this task or by its acceptance-test task
    {"id": "C2", "type": "command", "run": "python3 scripts/check_architecture.py", "expect": "exit 0"},
    {"id": "C3", "type": "suite",   "scope": "affected"}  // the project's suites the change can break
  ],
  "covers": ["REQ-2.1"],
  "depends_on": [2]
}
```

### Check types

| `type` | Decides | Observed by | Applies to |
|---|---|---|---|
| `test` | A named test passes (and, for an acceptance test, was not edited by the implementer) | The platform's run in the sandbox, parsed by `criteria_tests.results_from_output` | code, acceptance_tests |
| `suite` | The project's suites pass: `affected` (from `scripts/affected_tests.py`-style selection) or `all` | Same | code |
| `command` | A command exits as expected | Same; the command passes the command policy | code, ops, docs |
| `file` | A path exists / matches a pattern / is under a size | sha256 and content read by the daemon | docs, any |
| `metric` | A measured value meets a threshold (`accuracy >= 0.82` on a named held-out set, `p95 < 200ms`) | A command the platform runs that prints the metric in a declared format; never the agent's report | data, ml, ops |
| `link` | Every link in the named documents resolves | The platform's link check | docs |
| `person` | A person accepts against a stated question | The person's recorded decision | anything that cannot be checked otherwise; risk tier says who |

Rules:

1. **Every task has at least one check that is not `person`**, except a
   task whose `kind` the company has marked as person-judged (research, a
   design decision), and then the `person` check names the question.
2. A `test` check with `status: "to_write"` is written by an
   acceptance-test task the task depends on (spec planning already does this
   per covered requirement, `acceptance.with_test_tasks`), or by the task
   itself when the company allows it; in the second case the check is
   weaker and the evidence says so (`written_by_implementer: true`).
3. `suite: affected` is added by the planner to every `code` task; the
   selection is computed at verification time from the diff, not trusted
   from the plan.
4. Checks are **data the platform runs**, never instructions to a model.
   A model may propose them; validation decides whether they are runnable.

### Capabilities and profiles

Capabilities are the tools a run needs: `edit`, `shell`, `tests`, `browser`,
`network` (research hosts), `forge` (publish). A profile
([04](04-agent-runtime.md)) grants a set of them. The planner refuses
a task whose profile lacks a capability it needs and proposes the nearest
profile that has them; the person sees both.

| Profile | Capabilities |
|---|---|
| Developer, BackendDeveloper, FrontendDeveloper | edit, shell, tests |
| DevOps | edit, shell, tests, network (declared hosts) |
| DataEngineer | edit, shell, tests, network (declared data sources) |
| QA (acceptance tests) | edit (test paths only), shell, tests |
| TechWriter | edit (docs paths), shell (read-only commands), tests (link, file) |
| Designer | edit (frontend assets), browser |
| Architect | read, planning output; no edit, no shell |
| PO, ScrumMaster | planning output only |
| SecOps | read, shell (scanners), tests |

The table is data (`services/contracts/roles.py` grows a `capabilities`
map), checked by a test that every profile's tools in
[04](04-agent-runtime.md) match it.

## How a plan is made

```
objective / specification
        │
        ▼
  PO model call (JSON)  ──►  validate  ──►  propose to the person  ──►  start_sprint
        ▲                       │
        └──── one repair call ◄─┘  (with the validation errors)
```

1. **The PO call** returns the contract above per task (schema in the
   prompt, `structured=True`, as today). The prompt shows the project's
   stack profile commands (`Company.stack_profile`: install, test, lint,
   start, e2e), the existing tests' paths and the repository map, so the
   model names checks that exist or can exist.
2. **Validation** (new, deterministic, `services/planning/plan_check.py`):
   - each task has ≥1 non-`person` check (rule 1);
   - each `command`/`suite` check passes the command policy and uses a
     command the stack profile or the repository declares;
   - each `test` check names a path under a test folder of the project;
     with `to_write`, a task that writes it exists before this one in
     `depends_on`, or the implementer-writes flag is set;
   - the profile has every capability the checks and kind imply (`tests`
     for test/suite, `shell` for command/metric, `edit` for code/docs);
   - duplicates (`services/tasks/similarity.py`) proposed as today;
   - dependencies acyclic (as today, `dependencies.check_positions`).
3. **One repair call** with the list of errors when validation fails; what
   is still invalid after it is shown to the person as an error on that
   task, never silently refitted. The current silent fallback to "PO" and
   refit (`sprint_planner.py:313-326`, `sprint_team.py:178-189`) is
   removed.
4. **The person approves the plan** (as today with `plan_id`), now seeing
   each task's checks.

The deterministic fallback plans (`sprint_fallbacks.py`) get the same
contract: one `suite: affected` check per code task.

## Data model

`backlog_items` gains (migration `00xx_task_contract`):

| Column | Type | Note |
|---|---|---|
| `checks` | JSON | list of check objects; validated on write |
| `capabilities` | JSON | list of strings |
| `profile` | str null | the role that runs it; `assignee` stays for a person |
| `kind` | str null | widened enum; `acceptance_tests` keeps its meaning |

Existing rows: `checks = [{"type":"suite","scope":"affected"}]` for tasks
with an assignee that has `tests`, else `[]` with `kind = null`, read as
legacy (the Verifier treats a legacy task without checks as
`unverifiable`, never `verified`; [01](01-verification.md)).

`BacklogItemIn` (`schemas.py:145`) gains the same fields; `start_sprint`
(`routers/sprint.py:74`) stops coercing `kind` to `None` for the widened
values and refuses a task that fails `plan_check` (422 with the errors).

## Interfaces

- `POST /v1/plan_sprint` (exists): response adds per task `checks`,
  `capabilities`, `profile`, and `validation: {ok, errors[]}`.
- `POST /v1/start_sprint` (exists): accepts the new fields; 422 on an
  invalid task.
- `PUT /v1/backlog_items/{id}/checks` (new, Manager): edit a task's checks
  before it starts; re-validated; an event `checks_changed` records who.
- Event types (`services/tasks/task_events`): `checks_changed`.

## Non-software projects

The contract is what makes other project kinds possible without new
machinery: a data or ML task is a `kind: data|ml` task whose decisive check
is a `metric` the platform measures by running the project's evaluation
command in the sandbox; a documentation task's checks are `file` and
`link`. A project kind is a set of defaults (which checks the planner adds,
which profiles exist), stored on the company (`Company.project_kind`), not
a separate pipeline. Building the first non-software kind is out of the
scope of this design's phases; the contract keeps the door open.

## Invariants and their tests

| Invariant | Test |
|---|---|
| A started task has ≥1 non-`person` check unless its kind is person-judged | `test_plan_check.py::test_every_task_has_a_machine_check` |
| A task's profile has every capability its checks need | `test_plan_check.py::test_profile_capabilities_cover_checks` |
| No silent refit of an assignee | `test_sprint_planner.py::test_off_team_assignee_is_an_error_not_a_refit` |
| A `test` check `to_write` is written before the task runs | `test_plan_check.py::test_tests_to_write_come_first` |
| Sprint 3's task 18 is refused at planning | `test_plan_check.py::test_vague_validation_task_is_refused` (fixture from the recorded task) |

## Migration

Phase 1 of [09](09-migration.md). The validation can run first in report
mode (errors shown, nothing refused) for one sprint, then enforcing.

## Risks

- **The PO model names checks badly.** Validation catches what does not
  exist; the repair call fixes most; the person sees the rest. A check that
  exists but is weak (a test that asserts nothing) is the acceptance-test
  task's job and the reviewer's ([05](05-acceptance.md)).
- **Plans get longer.** Checks are short; the prompt shows existing tests
  so the model reuses them.
