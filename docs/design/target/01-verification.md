# 01. Verification: no "verified" without an observation that it works

Part of the [target architecture](README.md). Owner context: `evidence`
(it imports only `contracts` and `platform`; the runs it reads are given to
it by `loop`).

## Problem, measured

On 2026-11-20 the factory's company held 66 verifications, 57 `verified`
and 9 `refuted`, and **none contained a test run**. The mechanism:

1. `DELIVERY_TESTS_ENABLED` defaults to false (`config.py:62`), and the
   deployment had it false. The test block of the delivery
   (`services/loop/worker/deliver.py:307` and `:424`) is skipped, so no
   `test_run`, `ci` or `acceptance` key is written to the evidence, and
   **nothing records that tests were off**.
2. The Verifier adds `tests_run` and `sandbox` only `if "test_run" in
   evidence` (`services/evidence/verification.py:404`), and the criteria
   checks only if `evidence["acceptance"]` is set (`:429`).
3. `aggregate_verdict` (`:374-380`): any `refuted` → refuted; else any
   `unverifiable` → unverifiable; else **verified**. It looks only at the
   checks present.

So a missing check reads as a passed one. A run whose files exist and whose
imports resolve is `verified`, and POSITIONING's rule 3 ("`unverifiable` is
a real verdict") is broken by omission, not by any line that says so.

The same shape repeats elsewhere: `files_written` runs only if claims list
files or the daemon reported writes (`:402`); `tools_used`, `context_read`
and `sources` only if `tool_calls` is present (`:441`). Each is a place
where absence becomes approval.

## Principle

> **A verdict is computed over the checks a delivery requires, not over the
> checks that happened to run. A required check that did not run is
> `unverifiable`, with the reason.**

## Design

### Required checks

The set of checks a delivery requires is decided **before** looking at the
evidence, from the task and the company, by a pure function:

```python
# services/evidence/requirements.py (new, pure)
def required_checks(task: TaskContract, company: CompanyPolicy) -> list[Required]:
    """What this delivery must show, whatever the evidence holds."""
```

| Task | Required (always) | Required (when applicable) |
|---|---|---|
| any delivery that writes files | `files_written` | `protected_paths` when the company has the list on |
| `kind: code` | `tests_run` (the task's `test`/`suite` checks, [03](03-planning.md)), `grounded` | `criteria_tests` + `acceptance_tests_untouched` when it covers criteria; `standards`; `required_commands` when the company declares them; `application_started` when the stack profile has `start` and the company turned the app check on |
| `kind: acceptance_tests` | `files_written`, `tests_run` (the new tests are collected and fail for the right reason: not implemented) | — |
| `kind: docs` | `files_written`, the task's `file`/`link` checks | — |
| `kind: data`, `ml` | the task's `metric` checks | — |
| a task with a `command` check | `required_commands` | — |
| legacy task without checks | `tests_run` (suite: affected) | — |

`verify_agent_run` then:

1. computes `required = required_checks(task, company)`;
2. runs every check whose inputs exist (as today);
3. for every required check that did not produce a result, adds it with
   `outcome: "unverifiable"` and `observation: {"not_run": <reason>}`,
   where the reason is specific: `"tests disabled for this deployment"`,
   `"no test command for this project"`, `"daemon did not answer"`,
   `"sandbox policy refused the command"`;
4. aggregates over the full list (the rule itself is unchanged).

The reason is recorded at the point where the run was skipped: the delivery
writes `test_run = {"command": null, "reason": "tests disabled for this
deployment"}` when the switch is off, instead of writing nothing (the
release integration already does this, `services/release/integration.py:306`).

### Checks that confirm nothing

`risk_tier`, `tools_used` and `sandbox` always pass
(`verification.py:311`, `:356`, `contracts/sandbox_report.py`). They carry
information, not verification. They move out of `checks` into
`Verification.evidence["context"]`, so the list of checks holds only what
can refute, and a reader counting passes is not misled.

### The agent's own test claims

`claimed_tests_evidenced` (`:103`) compares an agent's "tests pass" with an
independent `ci` conclusion. It stays, and gains one rule: when the agent
ran tests inside its own loop ([04](04-agent-runtime.md)), that run is
recorded under `claims.self_test` and **never** satisfies `tests_run`. Only
the platform's run after delivery does.

### What the platform runs

After the agent stops and the daemon has committed the branch:

1. **A fresh sandbox** from the committed tree ([02](02-sandbox.md)); not
   the agent's working container, so nothing the agent left running or
   changed outside the tree influences the result.
2. Install (stack profile `install`), then the task's `test` and `suite`
   checks, then `command`, `metric`, `file`, `link` checks.
3. `suite: affected` is computed from the diff (folders written, as
   `stack_roots.selected` does today, `workspace/stack_roots.py:280`, and
   per test file where the stack allows it).
4. Every run is recorded with: command, exit code, **duration** (missing
   today; neither `record_test_run`, `workspace_daemon.py:211`, nor the
   daemon's reply, `vscode-daemon/shell_exec.py:182-212`, carries it),
   the output tail, the full log's object id, the sandbox's observed mode
   and image digest, and the tree sha it ran on.

### The verdict's meaning, stated in the record

`Verification` gains `required` (the list computed in step 1) and
`policy_version`, so any later reader can recompute the verdict from the
row alone and see which rule produced it.

## Deployment state: the switch can no longer be silent

`DELIVERY_TESTS_ENABLED` disappears as an on/off switch. Tests run by
default. What remains:

| State | How it is reached | What the platform says |
|---|---|---|
| `tests: on` | default | nothing special |
| `tests: off` | `DELIVERY_TESTS=off` **and** a person's recorded acknowledgement on the company (`POST /v1/companies/{id}/acknowledgements`, kind `tests_off`, Owner) | `/health` → `degraded` with the reason; every verification `unverifiable` with `tests disabled`; a banner on the board and on each task; `start_sprint` returns 409 unless the acknowledgement exists |
| `tests: no command` | the project has no test command | per task `unverifiable` with `no test command`; the planner ([03](03-planning.md)) refuses code tasks without a runnable check |

`/health` (`main.py:270`) today always answers `healthy`; `/health/deep`
(`:281`) probes Postgres, NATS, Neo4j and the proxy but not the daemon, the
tests or the sandbox. Both gain a `verification` section: tests state,
sandbox mode, daemon presence, and the HTTP status follows the severity
(200 healthy, 200 with `degraded`, 503 down).

## Data model

| Change | Where |
|---|---|
| `Verification.required` JSON, `Verification.policy_version` str | migration |
| `checks` hold only refutable checks; `evidence["context"]` holds risk tier, tools used, sandbox | Verifier |
| `test_run.duration_ms`, `test_run.tree_sha`, `test_run.image_digest` | daemon reply + `record_test_run` |
| `company_acknowledgements` table: id, company_id, kind, reason, by, at, expires_at | migration |

Existing verifications are not rewritten. A migration marks them
`policy_version = "v0"`, and the board shows `verified (v0: no test run)`
for v0 rows that hold no `tests_run`, so history stays honest without being
altered.

## Interfaces

- `verify_agent_run(session, run, evidence, task, company)` gains the task
  and company policy (both plain data from `contracts`, keeping `evidence`'s
  imports to `contracts` and `platform`).
- `POST /v1/companies/{id}/acknowledgements` (Owner), `GET` (Viewer).
- `/health`, `/health/deep`: `verification` section; HTTP status by severity.

## Invariants and their tests

| Invariant | Test |
|---|---|
| A code delivery with no `tests_run` result is never `verified` | `test_verification_required.py::test_missing_test_run_is_unverifiable` |
| Every required check appears in the result, ran or not | `test_verification_required.py::test_every_required_check_is_listed` |
| An agent's own test run never satisfies `tests_run` | `test_verification_required.py::test_self_test_is_a_claim` |
| No check in `checks` always passes | `test_verification_required.py::test_no_unconditional_pass_in_checks` (scans the check constructors) |
| The verdict is recomputable from the row | `test_verification_required.py::test_verdict_recomputes_from_required_and_checks` |
| `start_sprint` refuses with tests off and no acknowledgement | `test_sprint_start_preconditions.py::test_tests_off_needs_acknowledgement` |
| `/health` is degraded with tests off | `test_health_verification.py` |
| The 66 recorded verifications re-verified under the new rule give 0 `verified` | `test_verification_required.py::test_sprint3_fixture_is_unverifiable` (fixture exported from the live rows) |

## Migration

Phase 0 of [09](09-migration.md), before sprint 3 resumes: required checks,
the recorded reason when tests are off, the acknowledgement, `/health`.
Moving the always-pass checks out of `checks` is in the same PR, with the
board reading them from `context`.

## Risks

- **More `unverifiable`.** That is the point: it is the honest answer while
  the sandbox is not ready. The board says why, per task, and the
  acknowledgement makes it a decision a person took.
- **Tests that are flaky.** A flaky run is recorded as it was; a re-run is a
  new observation, never an overwrite. Quarantining a test is a company
  standard with an exception and an expiry (`company_standard_exceptions`),
  not a silent skip.
