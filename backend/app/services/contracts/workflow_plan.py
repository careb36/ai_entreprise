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
  holds) in place of the company's, and counts rework in one shared budget
  (``rework_counting: "shared"``, today's) or one per source
  (``"per_source"``: the text gate, the delivery gate and each reviewer).
- ``notify``: the ``notify`` steps, each with the keys it follows
  (``after``, transitively, without other notify steps). A notify step is
  outside the worker's stage order: it never blocks, never settles a task
  and nothing waits for it (§3.4), so a step whose ``after`` names one is
  refused, and so is one that follows the ``approve`` step, which finishes
  only when the task closes: notifying then is the after-done workflow's
  (slice 8, ``workflow_release_plan``), and the webhook's ``task_done``
  already says it.
- ``reviews``: the ``review`` steps in order, each with its ``key``, the
  ``role`` it names and its ``group`` (slice 5: one or more, each by another
  role; the run time rule that no role reviews its own work is
  ``worker/review_steps``). Since slice 7 reviews that become ready together
  share a group and run in parallel: a fan-out over the current delivery,
  then a join that every step after them waits for (§3.3). A group whose
  join some later step does not wait for is refused (``engine_join``), and
  so is a step of another type beside a review (``engine_order``).
- ``approve``: the ``approve`` step's ``when`` and ``approver`` (slice 5):
  ``person_only`` or a subset of the Manager policy's accept rules, which
  only ever narrows the policy (I9); ``None`` without one.
- ``producer``: who the ``produce`` step names (slice 9). ``llm``, today's:
  the task worker's model call, or the console producer the company named
  for the role in Settings → Console producers, with the model producing
  when that one cannot run, as today. ``console``: the console producer is
  required; when none can run, the task waits for a person rather than the
  model producing it (``worker/workflow_produce``).
- ``refusals``: what this slice's engine cannot run yet, each by name, with
  the slice that brings it (§7). The engine never runs part of a definition
  and never falls back to the built-in for a definition an Owner activated:
  activation is a 409 while any refusal holds, and the worker blocks the
  task for a person if one is found at run time (both by this function).

What slice 3 runs is today's loop with two choices a definition may make:
whether QA's review is in it (§9 decision 1), and whether an ``approve``
step is written out (the guard asks a person either way, I2). Slice 5 adds
its budgets, reviews by any catalogue role in sequence, and an ``approve``
step that asks for acceptance every time or narrows who may accept, its
``notify`` steps and a rework budget per source; slice 7, reviews side by
side; slice 9, a ``produce`` step that requires the console producer.
Every other field must say what today's loop does. Since slice 8 an after-done or sprint-close
definition is planned by ``workflow_release_plan``.

Pure: no I/O. Taken from Aixle Flow (Apache 2.0), read as data only:
ready-set scheduling with an unsatisfiable graph treated as a failure, and
parallel steps as the steps of one ready set joined by every step after.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from services.contracts import workflow_release_plan
from services.contracts.workflows import (
    ACCEPTANCE_TESTS_KIND,
    APPROVE_RULES,
    ASSIGNEE,
    PERSON_ONLY,
    WORK,
    ancestors,
    ready_sets,
    steps_of,
)

# The worker's stages, in the order it runs them.
STAGES = ("produce", "run_tests", "verify", "review", "approve")
# A step outside the stage order: it follows steps and nothing follows it.
NOTIFY = "notify"
PER_SOURCE = "per_source"
# Per type: the config today's loop runs, a missing field reading as this.
_TODAY: dict[str, dict[str, Any]] = {
    "produce": {"role": ASSIGNEE, "producer": "llm"},
    "run_tests": {"install": "profile", "app_check": "deployment"},
    "verify": {},
    "review": {"role": "QA"},
    "approve": {"when": "guard", "approver": sorted(APPROVE_RULES)},
}
# Config the engine runs whatever the value the validator allows (slice 5).
_RUNS_ANY = {
    ("review", "role"),
    ("approve", "when"),
    ("approve", "approver"),
    # Slice 9: ``llm`` (today's) or ``console`` (the console producer, required).
    ("produce", "producer"),
}
LLM, CONSOLE = "llm", "console"
# A type that may appear more than once, one step after another.
_REPEATABLE = ("review",)
# The slice of §7 that brings what this one refuses; ``None``: no slice plans
# it (a second step of a type other than ``review``).
_LATER: dict[str, int | None] = {
    "type": None,
    "config": 5,
    "count": None,
    "order": None,
    "join": None,
    "after_done": None,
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
        out.append(
            _refusal(
                "engine_config",
                f"{step['type']} with {name}={value!r} is not run yet; "
                f"today's loop runs {name}={today.get(name)!r}",
                "config",
                step["key"],
            )
        )
    return out


def plan(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Whether the engine runs *definition* as written: ``runs``, the
    ``order`` of its steps, ``has_review`` and the ``refusals``."""
    refusals: list[dict] = []
    if definition.get("lifecycle") in workflow_release_plan.RELEASE_LIFECYCLES:
        # After-done and sprint-close workflows (slice 8).
        return workflow_release_plan.plan(definition)
    if definition.get("lifecycle") != WORK:
        refusals.append(
            _refusal("engine_lifecycle", "not a lifecycle the engine runs", "type")
        )
        return _result(refusals, [], False)
    kind = (definition.get("applies_to") or {}).get("kind")
    all_steps = steps_of(definition)
    notify, refusals = _notify_steps(all_steps)
    told = {n["key"] for n in notify}
    steps = [
        {**s, "after": [k for k in s["after"] if k not in told]}
        for s in all_steps
        if s["type"] != NOTIFY
    ]
    seen: dict[str, str] = {}
    for step in steps:
        if step["type"] not in STAGES:
            refusals.append(
                _refusal(
                    "engine_step_type",
                    f"a {step['type']} step is not run in a work workflow",
                    "type",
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
    sets, _ = ready_sets(steps)
    never = ready_sets(all_steps)[1]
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
    by_key = {s["key"]: s for s in steps}
    side = [r for r in sets if len(r) > 1]
    if ranks != sorted(ranks) or any(
        by_key[k]["type"] != "review" for r in side for k in r
    ):
        refusals.append(
            _refusal(
                "engine_order",
                "the steps must follow one another in the order "
                + " → ".join(STAGES)
                + "; only reviews run side by side",
                "order",
            )
        )
    refusals += _joins(steps, sets)
    for required in ("produce", "verify"):
        if required not in seen:
            refusals.append(
                _refusal(
                    "engine_step_count",
                    f"a work workflow runs one {required} step",
                    "count",
                )
            )
    group = {
        k: i
        for i, keys in enumerate(s for s in sets if _reviews_in(s, by_key))
        for k in keys
    }
    reviews = [
        {
            "key": k,
            "role": by_key[k]["config"].get("role", "QA"),
            "group": group[k],
        }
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
    produce = next((s for s in steps if s["type"] == "produce"), None)
    producer = (produce or {}).get("config", {}).get("producer", LLM)
    result = _result(refusals, order, bool(reviews), reviews, approve, notify)
    return {**result, "producer": CONSOLE if producer == CONSOLE else LLM}


def _reviews_in(keys: list[str], by_key: Mapping[str, Mapping[str, Any]]) -> bool:
    return any(by_key[k]["type"] == "review" for k in keys)


def _joins(steps: list[dict[str, Any]], sets: list[list[str]]) -> list[dict]:
    """A set of reviews side by side is a fan-out; every step that becomes
    ready after it must wait for each of its branches (the join, §3.3)."""
    before = ancestors(steps)
    out: list[dict] = []
    for index, ready in enumerate(sets):
        if len(ready) < 2:
            continue
        for later in (k for keys in sets[index + 1 :] for k in keys):
            missed = [k for k in ready if k not in before.get(later, set())]
            if missed:
                out.append(
                    _refusal(
                        "engine_join",
                        f"{later} does not wait for {', '.join(missed)}: every step "
                        "after reviews side by side waits for all of them",
                        "join",
                        later,
                    )
                )
    return out


def _notify_steps(steps: list[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    """The notify steps, each with the stage steps it follows, and why the
    engine refuses any of them."""
    by_key = {s["key"]: s for s in steps}
    before = ancestors(steps)
    notify: list[dict] = []
    refusals: list[dict] = []
    for step in steps:
        if step["type"] == NOTIFY:
            follows = sorted(
                k for k in before.get(step["key"], ()) if by_key[k]["type"] != NOTIFY
            )
            notify.append({"key": step["key"], "after": follows})
            if any(by_key[k]["type"] == "approve" for k in follows):
                refusals.append(
                    _refusal(
                        "engine_notify_after_close",
                        "a notify step after the approve step would run when the "
                        "task closes: bind an after-done workflow with a notify "
                        "step to the done column, or rely on the webhook's "
                        "task_done event",
                        "after_done",
                        step["key"],
                    )
                )
        elif any(by_key.get(k, {}).get("type") == NOTIFY for k in step["after"]):
            refusals.append(
                _refusal(
                    "engine_after_notify",
                    "no step waits for a notify step: a notify never blocks",
                    "type",
                    step["key"],
                )
            )
    return notify, refusals


def rework_counting(definition: Mapping[str, Any]) -> str:
    """How the definition counts rework: ``shared`` (today's) or ``per_source``."""
    limits = definition.get("limits")
    counting = limits.get("rework_counting") if isinstance(limits, Mapping) else None
    return PER_SOURCE if counting == PER_SOURCE else "shared"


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
    notify: list[dict] | None = None,
) -> dict:
    return {
        "runs": not refusals,
        "refusals": refusals,
        "order": order,
        "has_review": has_review,
        "reviews": reviews or [],
        "approve": approve,
        "notify": notify or [],
        "producer": LLM,
    }
