"""What the engine runs of a work workflow, and what it cannot run yet
(``docs/WORKFLOWS.md`` §7.3, slice 3; issue #829).

``plan(definition)`` reads a work definition the validator accepts and
answers whether the task worker can run it as written, and how:

- ``order``: the steps in the order they become ready
  (``workflows.ready_sets``). Every set holds one step, in the worker's
  stage order (``STAGES``): produce, the tests, verify, the review, the
  acceptance. A step that never becomes ready is a refusal, never skipped.
- ``has_review``: whether a ``review`` step reads the work. Without one, the
  terminal guard closes a verified delivery on evidence
  (``closed_on_evidence``, actor ``system``) or asks a person.
- ``limits``: since slice 5 the engine applies a definition's budgets
  (``rework`` and ``review_failures``, within the ceiling the validator
  holds) in place of the company's; one shared rework budget, as today.
- ``reviews``: the ``review`` steps in order, each with its ``key`` and the
  ``role`` it names (slice 5: one or more, each by another role; the run
  time rule that no role reviews its own work is ``worker/review_steps``).
- ``approve``: the ``approve`` step's ``when`` and ``approver`` (slice 5):
  ``person_only`` or a subset of the Manager policy's accept rules, which
  only ever narrows the policy (I9); ``None`` without one.
- ``refusals``: what this slice's engine cannot run yet, each by name, with
  the slice that brings it (§7). The engine never runs part of a definition
  and never falls back to the built-in for a definition an Owner activated:
  activation is a 409 while any refusal holds, and the worker blocks the
  task for a person if one is found at run time (both by this function).

What slice 3 runs is today's loop with two choices a definition may make:
whether QA's review is in it (§9 decision 1), and whether an ``approve``
step is written out (the guard asks a person either way, I2). Slice 5 adds
its budgets, reviews by any catalogue role in sequence, and an ``approve``
step that asks for acceptance every time or narrows who may accept. Every
other field must say what today's loop does; the rest (``notify``, a rework
budget per source) comes later in slice 5, and with slices 7, 8 and 9.

Pure: no I/O. Taken from Aixle Flow (Apache 2.0), read as data only:
ready-set scheduling with an unsatisfiable graph treated as a failure.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from services.contracts.workflows import (
    ACCEPTANCE_TESTS_KIND,
    APPROVE_RULES,
    ASSIGNEE,
    PERSON_ONLY,
    WORK,
    ready_sets,
    steps_of,
)

# The worker's stages, in the order it runs them.
STAGES = ("produce", "run_tests", "verify", "review", "approve")
# Per type: the config today's loop runs, a missing field reading as this.
_TODAY: dict[str, dict[str, Any]] = {
    "produce": {"role": ASSIGNEE, "producer": "llm"},
    "run_tests": {"install": "profile", "app_check": "deployment"},
    "verify": {},
    "review": {"role": "QA"},
    "approve": {"when": "guard", "approver": sorted(APPROVE_RULES)},
}
# Config the engine runs whatever the value the validator allows (slice 5).
_RUNS_ANY = {("review", "role"), ("approve", "when"), ("approve", "approver")}
# A type that may appear more than once, one step after another.
_REPEATABLE = ("review",)
# The slice of §7 that brings what this one refuses; ``None``: no slice plans
# it (a second step of a type other than ``review``).
_LATER: dict[str, int | None] = {
    "notify": 5,
    "limits": 5,
    "config": 5,
    "count": None,
    "order": 7,
    "lifecycle": 8,
    "console": 9,
}


def _refusal(reason: str, detail: str, later: str, step: str | None = None) -> dict:
    return {
        "reason": reason,
        "step": step,
        "detail": detail,
        "slice": _LATER[later],
    }


def criteria_for(kind: str | None) -> str:
    """The criteria rule today's loop applies to a task of *kind*."""
    return "run" if kind == ACCEPTANCE_TESTS_KIND else "pass"


def _config(step: Mapping[str, Any], kind: str | None) -> list[dict]:
    today = dict(_TODAY[step["type"]])
    if step["type"] == "run_tests":
        today["criteria"] = criteria_for(kind)
    out = []
    for name, value in step["config"].items():
        if name == "approver" and isinstance(value, list):
            value = sorted(map(str, value))
        if value == today.get(name) or (step["type"], name) in _RUNS_ANY:
            continue
        later = "console" if (name, value) == ("producer", "console") else "config"
        out.append(
            _refusal(
                "engine_config",
                f"{step['type']} with {name}={value!r} is not run yet; "
                f"today's loop runs {name}={today.get(name)!r}",
                later,
                step["key"],
            )
        )
    return out


def plan(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Whether the engine runs *definition* as written: ``runs``, the
    ``order`` of its steps, ``has_review`` and the ``refusals``."""
    refusals: list[dict] = []
    if definition.get("lifecycle") != WORK:
        refusals.append(
            _refusal(
                "engine_lifecycle",
                "after-done and sprint-close workflows are recorded, not run yet",
                "lifecycle",
            )
        )
        return _result(refusals, [], False)
    limits = definition.get("limits") or {}
    if isinstance(limits, Mapping) and limits.get("rework_counting") == "per_source":
        refusals.append(
            _refusal(
                "engine_limits",
                "a rework budget per source is not applied yet; one shared "
                "budget per task is, as today",
                "limits",
            )
        )
    kind = (definition.get("applies_to") or {}).get("kind")
    steps = steps_of(definition)
    seen: dict[str, str] = {}
    for step in steps:
        if step["type"] not in STAGES:
            refusals.append(
                _refusal(
                    "engine_step_type",
                    f"a {step['type']} step is not run yet",
                    "notify",
                    step["key"],
                )
            )
            continue
        if step["type"] in seen and step["type"] not in _REPEATABLE:
            refusals.append(
                _refusal(
                    "engine_step_count",
                    f"a second {step['type']} step is not run yet",
                    "count",
                    step["key"],
                )
            )
        seen[step["type"]] = step["key"]
        refusals += _config(step, kind)
    sets, never = ready_sets(steps)
    if never:
        refusals.append(
            _refusal(
                "engine_unready",
                "these steps never become ready: " + ", ".join(never),
                "order",
                never[0],
            )
        )
    order = [key for ready in sets for key in ready]
    types = [next(s["type"] for s in steps if s["key"] == k) for k in order]
    ranks = [STAGES.index(t) for t in types if t in STAGES]
    if any(len(ready) > 1 for ready in sets) or ranks != sorted(ranks):
        refusals.append(
            _refusal(
                "engine_order",
                "the steps must follow one another in the order "
                + " → ".join(STAGES)
                + "; parallel steps are not run yet",
                "order",
            )
        )
    for required in ("produce", "verify"):
        if required not in seen:
            refusals.append(
                _refusal(
                    "engine_step_count",
                    f"a work workflow runs one {required} step",
                    "count",
                )
            )
    by_key = {s["key"]: s for s in steps}
    reviews = [
        {"key": k, "role": by_key[k]["config"].get("role", "QA")}
        for k in order
        if by_key[k]["type"] == "review"
    ]
    approve = next(
        (
            {
                "key": k,
                "when": by_key[k]["config"].get("when", "guard"),
                "approver": approvers(by_key[k]["config"]),
            }
            for k in order
            if by_key[k]["type"] == "approve"
        ),
        None,
    )
    return _result(refusals, order, bool(reviews), reviews, approve)


def approvers(config: Mapping[str, Any]) -> str | list[str]:
    """Who an ``approve`` step lets accept: ``person_only``, or the accept
    rules it names (all of them when it names none). At run time only their
    intersection with the company's Manager policy applies (I9)."""
    value = config.get("approver")
    if value == PERSON_ONLY:
        return PERSON_ONLY
    if isinstance(value, list):
        return sorted(r for r in map(str, value) if r in APPROVE_RULES)
    return sorted(APPROVE_RULES)


def _result(
    refusals: list[dict],
    order: list[str],
    has_review: bool,
    reviews: list[dict] | None = None,
    approve: dict | None = None,
) -> dict:
    return {
        "runs": not refusals,
        "refusals": refusals,
        "order": order,
        "has_review": has_review,
        "reviews": reviews or [],
        "approve": approve,
    }
