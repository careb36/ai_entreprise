"""Workflows as data: the closed list of step types, the graph helpers, the
terminal guard on ``done`` and the built-in defaults (``docs/WORKFLOWS.md``,
slice 1; issue #829).

A workflow is a small DAG of typed steps: a ``name``, a ``version``, a
``lifecycle`` (``work`` for a ``todo`` column or a task kind, ``after_done``
for a ``done`` column, ``sprint_close``), an optional ``applies_to`` and its
``steps``, each with a ``key``, a ``type``, ``after`` (the keys it waits for)
and a ``config`` limited to the fields its type allows. Rework is not an
edge: a send-back ends the attempt and the next one starts at the nearest
upstream ``produce``, so the graph stays acyclic.

- ``STEP_TYPES`` is the closed list. Each type declares in code what it
  consumes and produces, and whether each item is a claim, an observation, a
  decision or a record; a definition cannot change it, and there is no
  script or custom type. Only ``verify`` writes a ``Verification``.
- Every workflow ends in the implicit terminal guard, ``close``
  (``terminal_guard``), which a company cannot place, configure or remove.
  It reads the latest Verification and the reasons a person must accept
  (the risk tier, the autonomy level and the loop's other holds, which the
  caller reads from the same function the review stage calls).
- ``builtin_for`` gives the built-in definitions, which equal today's loop:
  with nothing configured they are what applies. They carry no ``limits``,
  so the company's and the deployment's settings apply as they do today.

Taken from Aixle Flow (Apache 2.0), read as data only, none of its code run
or copied: versioned definitions with a server-computed sha256 to pin on a
run (``definition_sha256``), ``after`` edges with a cycle check that names
the path (``find_cycle``) and ready-set scheduling that treats an
unsatisfiable graph as a failure (``ready_sets``).

Pure: no I/O and no import of another context. The validator is
``workflow_validation``; the loop projects a task's record onto these steps
(``services/loop/workflow_view.py``). Nothing here runs a step.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

WORK = "work"
AFTER_DONE = "after_done"
SPRINT_CLOSE = "sprint_close"
LIFECYCLES = (WORK, AFTER_DONE, SPRINT_CLOSE)

# The implicit terminal guard: a reserved key and type no definition may use.
CLOSE = "close"
# A retry budget a company may set never goes above this (decision 5).
BUDGET_CEILING = 5
MAX_STEPS = 20
# The task kind whose built-in is QA's test-writing variant; the evidence
# context names it ``criteria_tests.ACCEPTANCE_KIND`` (a parity test).
ACCEPTANCE_TESTS_KIND = "acceptance_tests"

# What a step consumes or produces is one of these, never two at once.
CLAIM = "claim"
OBSERVATION = "observation"
DECISION = "decision"  # a person's, or the Manager agent's under its policy
RECORD = "record"  # a platform record that is not evidence
NATURES = (CLAIM, OBSERVATION, DECISION, RECORD)

# A step's reach into the task's worktree, for which steps may run side by
# side (Bernstein's conditions): a writer never shares the worktree.
WRITES = "write"
READS = "read"
NONE = "none"

# Config values: a tuple of allowed words, or one of these markers.
ROLE = "<role>"  # a catalogue role (``contracts/roles.ROLES``)
ROLE_OR_ASSIGNEE = "<role-or-assignee>"
APPROVERS = "<approvers>"  # "person_only", or a subset of APPROVE_RULES
ASSIGNEE = "assignee"
PERSON_ONLY = "person_only"
# The Manager policy's rules that accept a delivery
# (``management/manager_policy.RULES``; a parity test). An ``approve`` step
# may name a subset, never more (I9); at run time only the intersection with
# the company's policy applies.
APPROVE_RULES = ("accept_delivery", "accept_high_risk")


@dataclass(frozen=True)
class StepType:
    """One type of step and what it may do, fixed in code."""

    name: str
    actor: str
    lifecycles: tuple[str, ...]
    consumes: tuple[tuple[str, str], ...]
    produces: tuple[tuple[str, str], ...]
    may_decide: str
    config: Mapping[str, tuple[str, ...] | str] = field(default_factory=dict)
    # The type that must come before it, per lifecycle.
    needs_before: Mapping[str, str] = field(default_factory=dict)
    worktree: str = NONE
    # A stale attempt may simply run again; otherwise it is read back first.
    idempotent: bool = True
    writes_verification: bool = False
    # Its failure never affects the task.
    never_blocks: bool = False


STEP_TYPES: dict[str, StepType] = {
    "produce": StepType(
        name="produce",
        actor="role",
        lifecycles=(WORK,),
        consumes=(("task", RECORD), ("rework_feedback", CLAIM)),
        produces=(
            ("answer", CLAIM),
            ("files", CLAIM),
            ("summary", CLAIM),
            ("tool_calls", OBSERVATION),
            ("daemon_write_reply", OBSERVATION),
        ),
        may_decide="nothing; the text gate may send it back",
        config={"role": ROLE_OR_ASSIGNEE, "producer": ("llm", "console")},
        worktree=WRITES,
        idempotent=False,
    ),
    "run_tests": StepType(
        name="run_tests",
        actor="daemon",
        lifecycles=(WORK,),
        consumes=(("delivery", OBSERVATION),),
        produces=(
            ("install", OBSERVATION),
            ("test_results", OBSERVATION),
            ("criteria", OBSERVATION),
            ("app_check", OBSERVATION),
            ("sandbox_report", OBSERVATION),
        ),
        may_decide="nothing",
        config={
            "install": ("profile", "none"),
            "app_check": ("deployment", "off"),
            # Every criterion's test must pass, or (QA's test-writing task)
            # only run: its tests fail until the code exists.
            "criteria": ("pass", "run"),
        },
        needs_before={WORK: "produce"},
        worktree=WRITES,
    ),
    "verify": StepType(
        name="verify",
        actor="verifier",
        lifecycles=(WORK,),
        consumes=(("claims", CLAIM), ("observations", OBSERVATION)),
        produces=(("verification", OBSERVATION),),
        may_decide="the delivery gate: send back or block",
        needs_before={WORK: "produce"},
        writes_verification=True,
    ),
    "review": StepType(
        name="review",
        actor="role",
        lifecycles=(WORK,),
        consumes=(("deliverable", CLAIM), ("verification", OBSERVATION)),
        produces=(("verdict", CLAIM),),
        may_decide="send back; never closes alone",
        config={"role": ROLE},
        needs_before={WORK: "verify"},
        worktree=READS,
    ),
    "approve": StepType(
        name="approve",
        actor="person",
        lifecycles=(WORK,),
        consumes=(("verification", OBSERVATION), ("review", CLAIM)),
        produces=(("decision", DECISION),),
        may_decide="accept or send back",
        config={"when": ("guard", "always"), "approver": APPROVERS},
        needs_before={WORK: "verify"},
    ),
    "integrate": StepType(
        name="integrate",
        actor="daemon",
        lifecycles=(SPRINT_CLOSE,),
        consumes=(("done_tasks", RECORD),),
        produces=(("sprint_integration", OBSERVATION),),
        may_decide="nothing about a task",
        worktree=WRITES,
        idempotent=False,
    ),
    "publish": StepType(
        name="publish",
        actor="daemon",
        lifecycles=(AFTER_DONE, SPRINT_CLOSE),
        consumes=(("accepted_run", RECORD),),
        produces=(("run_publication", OBSERVATION),),
        may_decide="nothing about a task",
        needs_before={SPRINT_CLOSE: "integrate"},
        worktree=WRITES,
        idempotent=False,
    ),
    "notify": StepType(
        name="notify",
        actor="webhook_outbox",
        lifecycles=(WORK, AFTER_DONE, SPRINT_CLOSE),
        consumes=(("event", RECORD),),
        produces=(("delivery_record", RECORD),),
        may_decide="nothing; never blocks",
        never_blocks=True,
    ),
}

# Per lifecycle: the step types it allows and the ones it requires. A work
# workflow also needs ``run_tests`` while the company runs delivery tests;
# the validator adds it back (``workflow_validation``).
ALLOWED: dict[str, tuple[str, ...]] = {
    lifecycle: tuple(n for n, t in STEP_TYPES.items() if lifecycle in t.lifecycles)
    for lifecycle in LIFECYCLES
}
REQUIRED: dict[str, tuple[str, ...]] = {
    WORK: ("produce", "verify"),
    AFTER_DONE: (),
    SPRINT_CLOSE: ("integrate",),
}
# Steps a company may not remove, shown locked (§6): ``verify`` and the guard.
LOCKED = ("verify", CLOSE)


def canonical_json(definition: Mapping[str, Any]) -> str:
    """The definition's one byte form: sorted keys, no spaces, UTF-8."""
    return json.dumps(
        definition, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def definition_sha256(definition: Mapping[str, Any]) -> str:
    """The sha256 a run pins, always computed here, never taken from a caller
    (POSITIONING.md, rule 6)."""
    return hashlib.sha256(canonical_json(definition).encode("utf-8")).hexdigest()


def steps_of(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The definition's steps, each with ``after`` and ``config`` filled in."""
    return [
        {
            **step,
            "after": list(step.get("after") or []),
            "config": dict(step.get("config") or {}),
        }
        for step in definition.get("steps") or []
    ]


def find_cycle(steps: Sequence[Mapping[str, Any]]) -> list[str] | None:
    """The first cycle of ``after`` edges, as the path of keys that closes it
    (``["a", "b", "a"]``), or ``None``. Keys no step has are ignored."""
    after = {s["key"]: [k for k in s.get("after") or []] for s in steps}
    state: dict[str, int] = {}  # 1: on the path, 2: done
    path: list[str] = []

    def visit(key: str) -> list[str] | None:
        state[key] = 1
        path.append(key)
        for before in after.get(key, []):
            if before not in after:
                continue
            if state.get(before) == 1:
                return [*path[path.index(before) :], before]
            if state.get(before) is None and (found := visit(before)):
                return found
        path.pop()
        state[key] = 2
        return None

    for key in after:
        if state.get(key) is None and (found := visit(key)):
            # Written in the order the work flows: each step before its successor.
            return list(reversed(found))
    return None


def ready_sets(steps: Sequence[Mapping[str, Any]]) -> tuple[list[list[str]], list[str]]:
    """The steps in the order they become ready: each set waits only for the
    sets before it, in the definition's order within a set. The second value
    is the keys that never become ready (a cycle or an unknown key), which a
    scheduler treats as a failure, never as done."""
    pending = {s["key"]: set(s.get("after") or []) for s in steps}
    order = [s["key"] for s in steps]
    done: set[str] = set()
    sets: list[list[str]] = []
    while True:
        ready = [k for k in order if k in pending and pending[k] <= done]
        if not ready:
            break
        sets.append(ready)
        for key in ready:
            done.add(key)
            del pending[key]
    return sets, [k for k in order if k in pending]


def ancestors(steps: Sequence[Mapping[str, Any]]) -> dict[str, set[str]]:
    """Each step's transitive ``after``: every step that must finish before it."""
    after = {s["key"]: set(s.get("after") or []) for s in steps}
    memo: dict[str, set[str]] = {}

    def of(key: str, seen: frozenset[str]) -> set[str]:
        if key in memo:
            return memo[key]
        found: set[str] = set()
        for before in after.get(key, ()):
            if before in after and before not in seen:
                found |= {before} | of(before, seen | {before})
        memo[key] = found
        return found

    return {key: of(key, frozenset({key})) for key in after}


# --- the terminal guard ------------------------------------------------------

GUARD_CLOSE = "close"
GUARD_PERSON = "person"
GUARD_WAIT = "wait"
GUARD_REFUSE = "refuse"
# Why the guard did not close, by name (the UI words them).
NO_VERIFICATION = "no_verification"
NOT_VERIFIED = "not_verified"
REVIEW_PENDING = "review_pending"
REVIEW_NEEDS_WORK = "review_needs_work"
PERSON_MUST_ACCEPT = "person_must_accept"
# The event that closes a task: QA's approval, or, with no review step, the
# platform on a verified run (``closed_on_evidence``, actor ``system``).
CLOSED_BY_REVIEW = "reviewed"
CLOSED_ON_EVIDENCE = "closed_on_evidence"


def terminal_guard(
    *,
    verdict: str | None,
    has_review: bool,
    review_verdict: str | None,
    hold_reasons: Sequence[str],
) -> dict[str, Any]:
    """Whether a task may close ``done`` now, from the latest Verification's
    verdict, the review (when the workflow has one) and the reasons a person
    must accept, whatever ran before (I1, I2, I3, I10).

    ``decision`` is ``close``, ``person`` (an ``approve`` waits for a person),
    ``wait`` (a review is still to come) or ``refuse``; ``reasons`` names
    why. No task closes on a claim: without a ``verified`` Verification the
    answer is ``refuse``, whatever the review says.
    """
    if verdict is None:
        return {"decision": GUARD_REFUSE, "reasons": [NO_VERIFICATION]}
    if verdict != "verified":
        return {"decision": GUARD_REFUSE, "reasons": [NOT_VERIFIED]}
    if has_review and review_verdict == "needs_work":
        return {"decision": GUARD_REFUSE, "reasons": [REVIEW_NEEDS_WORK]}
    if has_review and review_verdict != "approved":
        return {"decision": GUARD_WAIT, "reasons": [REVIEW_PENDING]}
    if hold_reasons:
        return {
            "decision": GUARD_PERSON,
            "reasons": [PERSON_MUST_ACCEPT],
            "hold_reasons": list(hold_reasons),
        }
    return {
        "decision": GUARD_CLOSE,
        "reasons": [],
        "event": CLOSED_BY_REVIEW if has_review else CLOSED_ON_EVIDENCE,
    }


# --- the built-in definitions -------------------------------------------------

DEFAULT_NAME = "fabrique.default"
ACCEPTANCE_TESTS_NAME = "fabrique.acceptance_tests"
SPRINT_CLOSE_NAME = "fabrique.sprint_close"


def _work(name: str, kind: str | None, criteria: str, delivery_tests: bool) -> dict:
    """Today's loop for one task: the assignee produces, the daemon runs the
    tests (while delivery tests run), the Verifier verifies, QA reviews (the
    Architect when QA wrote the task, as today), and a person accepts when
    the guard says so: by hand, or the Manager agent under the company's
    policy."""
    steps: list[dict[str, Any]] = [
        {
            "key": "produce",
            "type": "produce",
            "after": [],
            "config": {"role": ASSIGNEE, "producer": "llm"},
        },
    ]
    if delivery_tests:
        steps.append(
            {
                "key": "tests",
                "type": "run_tests",
                "after": ["produce"],
                "config": {
                    "install": "profile",
                    "app_check": "deployment",
                    "criteria": criteria,
                },
            }
        )
    steps += [
        {
            "key": "verify",
            "type": "verify",
            "after": ["tests" if delivery_tests else "produce"],
            "config": {},
        },
        {"key": "qa", "type": "review", "after": ["verify"], "config": {"role": "QA"}},
        {
            "key": "accept",
            "type": "approve",
            "after": ["qa"],
            "config": {"when": "guard", "approver": list(APPROVE_RULES)},
        },
    ]
    return {
        "name": name,
        "version": 1,
        "lifecycle": WORK,
        "applies_to": {"kind": kind},
        "steps": steps,
    }


_SPRINT_CLOSE: dict[str, Any] = {
    "name": SPRINT_CLOSE_NAME,
    "version": 1,
    "lifecycle": SPRINT_CLOSE,
    "steps": [
        {"key": "integrate", "type": "integrate", "after": [], "config": {}},
        # Today's draft request once the integration passed its suite, under
        # the company's forge policy (``release/auto_publish``).
        {"key": "publish", "type": "publish", "after": ["integrate"], "config": {}},
    ],
}


def builtin_for(
    lifecycle: str, kind: str | None = None, *, delivery_tests: bool = True
) -> dict[str, Any] | None:
    """The built-in definition for *lifecycle* and a task's *kind*: QA's
    test-writing variant for ``acceptance_tests``, else the default; an
    after-done point runs nothing (``None``); the sprint's close integrates
    and, once the integration passed its suite and the forge policy allows
    it, publishes it as a draft request, as today. A new copy each time,
    safe to change."""
    if lifecycle == WORK:
        if kind == ACCEPTANCE_TESTS_KIND:
            return _work(ACCEPTANCE_TESTS_NAME, kind, "run", delivery_tests)
        return _work(DEFAULT_NAME, None, "pass", delivery_tests)
    if lifecycle == SPRINT_CLOSE:
        return copy.deepcopy(_SPRINT_CLOSE)
    return None


def registry() -> list[dict[str, Any]]:
    """The closed list as data, for a reader that shows it."""
    return [
        {
            "type": t.name,
            "actor": t.actor,
            "lifecycles": list(t.lifecycles),
            "consumes": [{"item": i, "nature": n} for i, n in t.consumes],
            "produces": [{"item": i, "nature": n} for i, n in t.produces],
            "may_decide": t.may_decide,
            "writes_verification": t.writes_verification,
            "never_blocks": t.never_blocks,
            "locked": t.name in LOCKED,
        }
        for t in STEP_TYPES.values()
    ]
