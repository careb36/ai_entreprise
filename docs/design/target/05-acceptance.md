# 05. Acceptance: done is decided by evidence

Part of the [target architecture](README.md). Owner context: `loop` (the
transitions), `evidence` (the verdict and the risk tier), `tasks` (the
record).

## Problem

- **A model decides done.** QA's `APPROVED:` moves a task to done unless a
  risk hold applies (`services/loop/worker/qa_review.py:212-226`, `:225`).
  QA is one call without tools, capped at 600 tokens
  (`services/loop/answers.py:19`), asked for "a brief review (2-3
  sentences)", and is never shown the Verifier's checks. POSITIONING rule 5
  ("do not use an LLM to decide whether a claim holds") is broken on the
  most important decision of the loop.
- **QA saw only the latest attempt.** Fixed on `fix/qa-reviews-task-branch`
  (the reviewer reads the branch diff from the daemon).
- **Three rework budgets.** The quality gate, the delivery gate and QA each
  count their own author's `NEEDS WORK` (default 2 each,
  `AUTOPILOT_MAX_REWORK_CYCLES`, `qa_review.py:54-60`, counted from events,
  `task_projection.py:259`), plus 3 failed reviews (`MAX_QA_REVIEW_FAILURES`,
  `review.py:45`), a retry and a recovery (`review.py:359`). Sprint 3's task
  18 was sent back 9 times.
- **The quality gate judges prose.** It sends back a delivery under 80 words
  (`quality_gate.py:28`, `:67-69`): a minimum on the agent's message, not on
  the work.
- **No transition rules.** `PATCH /v1/backlog/{id}` accepts any status for a
  Manager (`routers/sprint.py:493`); the only rules are an archived sprint
  and segregation of duties on done.

## The decision table

After every delivery the platform computes the next state from data only:

| Verification | Risk tier | Reviewer | Next |
|---|---|---|---|
| `refuted` | any | — | `todo` (rework) with the refuting checks as the brief, while budget remains; else `blocked` (waiting for a person) |
| `unverifiable` | any | — | `blocked` (waiting for a person), reason = the unverifiable checks' reasons; a person may accept as is, send back, or fix the environment and re-verify |
| `verified` | low | no blocking finding | **`done`** |
| `verified` | low | blocking finding | `todo` (rework) with the finding, while budget remains |
| `verified` | medium | any | `in_review` waiting for a person, with the reviewer's findings shown |
| `verified` | high | any | `blocked` (risk hold) waiting for a person with the acceptance right (`sod.ACCEPT_HELD`) |

The autonomy level (`HUMAN_LED_LEVEL`) and the company's policy shift the
thresholds (a human-led company holds every tier); the table above is the
default for autonomy 3.

A person's decision is always available and always recorded as
`approved_by_person` (exists, `task_events.py:487`) or `sent_back`, with the
evidence they saw. A person's acceptance of an `unverifiable` delivery is
recorded as **accepted unverified**, not as verified: the history keeps the
difference.

## The model reviewer

The reviewer stays because tests do not check everything: scope (did it do
what the task asked, nothing else), naming, an obvious design mistake, a
test that asserts nothing. Its place changes:

- **Input**: the task and its checks, the branch diff (from the daemon), the
  Verifier's checks with the test output tails, the agent's message
  labelled as a claim, the requirements, standards and procedures.
- **Tools**: read and search on the branch's worktree (read-only), so it can
  open a file instead of guessing from a patch.
- **Output** (structured, not prose with a marker):
  ```jsonc
  {"findings": [
     {"severity": "blocking|minor", "path": "…", "line": 12,
      "what": "…", "why": "…", "check": "C2"}   // optional link to a task check
   ],
   "summary": "…"}
  ```
- **Effect**: it cannot move a task to done. A `blocking` finding on a
  verified low-risk delivery sends it back once per finding set; minor
  findings are shown to the person and recorded. A reviewer that fails to
  answer in the schema twice is recorded as `review_failed` and the task
  follows the table without it (a verified low-risk delivery goes to done
  with `reviewer: unavailable` in the record), so a provider problem never
  blocks verified work.
- **When**: only on a `verified` delivery. Reviewing a refuted delivery is
  wasted: the refuting checks are the brief.

The reviewer is a profile ([04](04-agent-runtime.md)): QA's profile when
the task is code, the TechWriter's for docs.

## One rework budget

- `MAX_REWORKS` per task (default 3), counted from the task's events across
  every cause (Verifier refutation, reviewer finding). A person's send-back
  resets it (as today).
- Model-call failures are not reworks: they are retries of the same step,
  bounded separately (`MAX_TRANSIENT_RETRIES`, exists, `intake.py:232`).
- The quality gate is removed. Its useful parts move: "empty deliverable"
  and "unbalanced code fences" become parse errors of the delivery (the
  delivery did not produce files: retry the step, not a rework); the word
  minimum disappears.
- When the budget ends the task is `blocked` and the ScrumMaster's triage
  message names the checks that kept failing (exists, `messages._triage_blocked_task`).

## The rework brief

What the agent gets on rework (with [04](04-agent-runtime.md)):

- the refuting checks with their output tails, or the reviewer's blocking
  findings;
- the branch diff so far (it is in the worktree, and the brief says so);
- **edit, do not rewrite**: the instruction texts in the gates that ask for
  "every file in full" (`worker/review.py:293-296`,
  `worker/quality_gate.py:108`) are replaced.

## Transitions

A transition table (`services/tasks/transitions.py`, pure) lists the allowed
moves and who may make each:

| From → To | By |
|---|---|
| todo → in_progress | the worker (claim) |
| in_progress → in_review | the worker (delivered) |
| in_review → done | the decision table, or a person (Manager, SoD rules) |
| in_review → todo | the decision table (rework), or a person |
| any → blocked | the decision table, the worker (failure), a person |
| blocked → todo / in_review / done | a person; done only with SoD on held work |
| done → todo | a person (reopen), recorded |

`PATCH /v1/backlog/{id}` and every worker path go through it; a move not in
the table is a 409 with the reason.

## Data model

- Event kinds: `review_findings` (the reviewer's structured output),
  `accepted_unverified` (a person accepts an unverifiable delivery).
- `MAX_REWORKS` replaces `AUTOPILOT_MAX_REWORK_CYCLES` (read as a fallback
  for one release, with a deprecation warning).

## Invariants and their tests

| Invariant | Test |
|---|---|
| No path moves a task to done from a model's output alone | `test_acceptance_table.py::test_reviewer_cannot_approve` |
| An unverifiable delivery is never done without a person | `test_acceptance_table.py::test_unverifiable_waits_for_a_person` |
| A person's acceptance of unverifiable work is recorded as such | `test_acceptance_table.py::test_accepted_unverified_is_not_verified` |
| One budget across causes | `test_acceptance_table.py::test_one_rework_budget` (sprint 3 task 18's sequence as a fixture ends blocked at 3) |
| Every status change goes through the table | `test_transitions.py` (all routers and worker paths) |
| A reviewer outage does not block verified low-risk work | `test_acceptance_table.py::test_reviewer_down_does_not_block` |

## Migration

Phase 0 gives the reviewer the Verifier's output and the single budget;
Phase 3 of [09](09-migration.md) replaces the `APPROVED:` path with the
decision table and the structured reviewer.

## Risks

- **More work waits for a person at first** (every unverifiable delivery).
  That is the true state until the sandbox runs tests; it shrinks as Phase 0
  lands.
- **A weak test suite makes "verified" weak.** The acceptance-test tasks
  ([03](03-planning.md)) and the reviewer's "test that asserts nothing"
  finding are the counterweights; mutation testing of the acceptance tests
  is a later option.
