"""What the engine runs of an after-done or sprint-close workflow
(``docs/WORKFLOWS.md`` §3.1, §3.5 and §7.11, slice 8; issue #829).

These workflows consume work already accepted: an after-done workflow runs
when a task closes ``done`` in a ``done`` column a binding names, a sprint
workflow when the sprint closes. Their steps are recorded on their own run
(``models/workflow.ReleaseWorkflowRun``) and never move a task: no step here
may change completion (§3.1).

``plan(definition)`` answers, as ``workflow_plan.plan`` does for a work
workflow, whether the engine runs it as written:

- ``steps``: each step in the order it becomes ready (``ready_sets``), with
  its type and the steps it waits for (``after``, transitively). A step runs
  once every step it waits for finished, whatever that step's outcome: an
  outcome is recorded, never a verdict on the task.
- What runs, per lifecycle: after done, ``publish`` (once) and ``notify``;
  at the sprint's close, ``integrate`` (once, required, the integration the
  sprint runs today), ``publish`` (once, after it: the integration's draft
  request, under the forge policy) and ``notify``.
- ``notify`` never blocks: no step waits for one (``engine_after_notify``).
- ``refusals``: what the engine cannot run, by name. The engine never runs
  part of a definition: activation is a 409 while any holds, and a run that
  meets one at its start is refused and recorded, never half-run.

A local merge after done is not a step type: a merge into the base branch is
a release under the separation of duties (``platform/sod``), which an
automatic step would bypass (NIST SP 800-53 AC-5). Pure: no I/O.

Taken from Aixle Flow (Apache 2.0), read as data only: ready-set scheduling
with an unsatisfiable graph treated as a failure, and the version pinned on
each run.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from services.contracts import refusals as refusals_table
from services.contracts.workflows import (
    AFTER_DONE,
    SPRINT_CLOSE,
    ancestors,
    ready_sets,
    steps_of,
)

NOTIFY = "notify"
PUBLISH = "publish"
INTEGRATE = "integrate"
# The step types the engine runs per lifecycle, and those it runs at most once.
RUNS: dict[str, tuple[str, ...]] = {
    AFTER_DONE: (PUBLISH, NOTIFY),
    SPRINT_CLOSE: (INTEGRATE, PUBLISH, NOTIFY),
}
ONCE = (INTEGRATE, PUBLISH)
RELEASE_LIFECYCLES = (AFTER_DONE, SPRINT_CLOSE)


def _refusal(reason: str, detail: str, step: str | None = None) -> dict[str, Any]:
    # No later slice plans what this engine refuses (§7).
    return {
        "reason": reason,
        "step": step,
        "detail": detail,
        "slice": None,
        **refusals_table.beside(detail),
    }


def plan(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Whether the engine runs the after-done or sprint *definition* as
    written: ``runs``, its ``steps`` in order and the ``refusals``."""
    lifecycle = definition.get("lifecycle")
    steps = steps_of(definition)
    by_key = {s["key"]: s for s in steps}
    refusals: list[dict[str, Any]] = []
    seen: set[str] = set()
    for step in steps:
        kind = step["type"]
        if kind not in RUNS.get(str(lifecycle), ()):
            refusals.append(
                _refusal(
                    "engine_step_type",
                    refusals_table.say(
                        "engine_step_lifecycle", step_type=kind, lifecycle=lifecycle
                    ),
                    step["key"],
                )
            )
            continue
        if kind in ONCE and kind in seen:
            refusals.append(
                _refusal(
                    "engine_step_count",
                    refusals_table.say(
                        "engine_one_step_lifecycle", lifecycle=lifecycle, step_type=kind
                    ),
                    step["key"],
                )
            )
        seen.add(kind)
        if kind != NOTIFY and any(
            by_key.get(k, {}).get("type") == NOTIFY for k in step["after"]
        ):
            refusals.append(
                _refusal(
                    "engine_after_notify",
                    refusals_table.say("engine_after_notify"),
                    step["key"],
                )
            )
    if lifecycle == SPRINT_CLOSE and INTEGRATE not in seen:
        refusals.append(
            _refusal("engine_step_count", refusals_table.say("engine_one_integrate"))
        )
    sets, never = ready_sets(steps)
    if never:
        refusals.append(
            _refusal(
                "engine_unready",
                refusals_table.say("engine_unready", names=never),
                never[0],
            )
        )
    before = ancestors(steps)
    order = [key for ready in sets for key in ready]
    planned = [
        {
            "key": key,
            "type": by_key[key]["type"],
            "after": sorted(k for k in before.get(key, ()) if k in by_key),
        }
        for key in order
    ]
    return {
        "runs": not refusals,
        "refusals": refusals,
        "order": order,
        "steps": planned,
        "has_review": False,
        "reviews": [],
        "approve": None,
        "notify": [
            {"key": s["key"], "after": s["after"]}
            for s in planned
            if s["type"] == NOTIFY
        ],
    }


def ready(planned: list[Mapping[str, Any]], finished: set[str]) -> list[str]:
    """The steps not finished whose every predecessor finished, in order."""
    return [
        s["key"]
        for s in planned
        if s["key"] not in finished and set(s["after"]) <= finished
    ]
