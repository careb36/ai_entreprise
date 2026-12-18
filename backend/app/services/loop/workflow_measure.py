"""A work workflow version measured by the board's numbers (``docs/WORKFLOWS.md``
§3.6 and §7.8, slice 6; issue #829).

Versions are measured as procedures are (``learning/procedures.evaluate``),
by numbers the platform computes from the task record, never by a model and
never from an agent's report of its own work (POSITIONING.md, the
2026-10-18 amendment):

- **Baseline** (``baseline_for``, at activation). The last
  ``BASELINE_SPRINTS`` completed sprints, fixed by id, and their numbers over
  the tasks the version would have run: those of its kind, or every kind but
  QA's test-writing one for a version for any kind (§8: numbers that cannot
  be compared across workflows are not compared).
- **Measurement** (``measure``). The tasks pinned to the version
  (``task_workflow_runs``) in the first ``MEASURE_AFTER_SPRINTS`` completed
  sprints after activation: rework requests per task, the blocked share (a
  task waiting for a person to accept a high-risk delivery is not a
  failure, as in ``procedures.board_metrics``) and the first-attempt share
  (done with no rework request and no person's send-back, as the routing
  record counts it).
- **Verdict** (``judge``, pure). ``reverted`` when rework per task rises by
  more than ``REWORK_TOLERANCE`` (0.25), the blocked share by more than
  ``BLOCKED_TOLERANCE`` (0.10), or the first-attempt share falls by more than
  ``FIRST_ATTEMPT_TOLERANCE`` (0.10, §9 decision 4); otherwise ``kept``.
  Before the window closes there is no verdict. With fewer than
  ``MIN_TASKS`` tasks on either side it is ``unmeasured``: at ten tasks one
  task moves a share by exactly the tolerance, never past it, so no single
  task can revert an Owner's version.

The rework and blocked tolerances and the windows are read from
``learning/procedures``, a protected module, so a version and a procedure
are judged by the same rule. What a verdict does is ``workflow_revert``'s.
"""

from __future__ import annotations

from typing import Any

from models import BacklogItem, TaskWorkflowRun, WorkflowDefinition
from sqlmodel import Session, select

from services.contracts import workflows
from services.learning import procedures
from services.tasks import task_projection

BASELINE_SPRINTS = procedures.BASELINE_SPRINTS
MEASURE_AFTER_SPRINTS = procedures.MEASURE_AFTER_SPRINTS
REWORK_TOLERANCE = procedures.REWORK_TOLERANCE
BLOCKED_TOLERANCE = procedures.BLOCKED_TOLERANCE
# §9 decision 4: new with workflows, the same size as the blocked share's.
FIRST_ATTEMPT_TOLERANCE = 0.10
# The fewest tasks a side needs to be judged (module docstring).
MIN_TASKS = 10
KEPT, REVERTED, UNMEASURED = "kept", "reverted", "unmeasured"


def kind_of(graph: Any) -> str | None:
    applies = graph.get("applies_to") if isinstance(graph, dict) else None
    return applies.get("kind") if isinstance(applies, dict) else None


def numbers(session: Session, items: list[BacklogItem]) -> dict[str, Any]:
    """Rework requests per task, the blocked share and the first-attempt
    share of *items*, from their events (or their thread before events)."""
    records = task_projection.records_for(session, items)
    tasks = len(items)
    rework = blocked = first = 0
    for item in items:
        record = records[item.id]
        requests = record.rework_request_count()
        rework += requests
        if item.status == "blocked" and not record.awaits_risk_acceptance():
            blocked += 1
        if (
            item.status == "done"
            and requests == 0
            and record.last_send_back_at() is None
        ):
            first += 1

    def share(count: int) -> float:
        return round(count / tasks, 3) if tasks else 0.0

    return {
        "tasks": tasks,
        "rework_per_task": share(rework),
        "blocked_rate": share(blocked),
        "first_attempt_rate": share(first),
    }


def population(
    session: Session, sprint_ids: list[int], kind: str | None
) -> list[BacklogItem]:
    """The tasks of *sprint_ids* a version for *kind* would have run."""
    if not sprint_ids:
        return []
    items = session.exec(
        select(BacklogItem).where(BacklogItem.sprint_id.in_(sprint_ids))  # type: ignore[attr-defined]
    ).all()
    if kind is not None:
        return [i for i in items if i.kind == kind]
    return [i for i in items if i.kind != workflows.ACCEPTANCE_TESTS_KIND]


def pinned(
    session: Session, definition_id: int, sprint_ids: list[int]
) -> list[BacklogItem]:
    """The tasks of *sprint_ids* with a run pinned to *definition_id*."""
    if not sprint_ids:
        return []
    ids = set(
        session.exec(
            select(TaskWorkflowRun.task_id).where(
                TaskWorkflowRun.definition_id == definition_id
            )
        ).all()
    )
    if not ids:
        return []
    return list(
        session.exec(
            select(BacklogItem).where(
                BacklogItem.id.in_(ids),  # type: ignore[union-attr]
                BacklogItem.sprint_id.in_(sprint_ids),  # type: ignore[attr-defined]
            )
        ).all()
    )


def baseline_for(session: Session, row: WorkflowDefinition) -> dict[str, Any] | None:
    """The numbers *row* must not fall below, fixed at its activation; None
    for a version the engine does not run (after-done, sprint close)."""
    if row.lifecycle != workflows.WORK:
        return None
    completed = procedures.completed_sprint_ids(session, row.company_id)
    sprint_ids = completed[-BASELINE_SPRINTS:]
    kind = kind_of(row.graph)
    return {
        "after_sprint_id": completed[-1] if completed else 0,
        "sprint_ids": sprint_ids,
        "kind": kind,
        **numbers(session, population(session, sprint_ids, kind)),
    }


def _at(limit: float) -> float:
    """A limit to the numbers' own precision, so 0.8 - 0.1 is 0.7 and a
    share exactly at the tolerance is within it."""
    return round(limit, 3)


def judge(
    baseline: dict[str, Any], measured: dict[str, Any] | None
) -> tuple[str | None, list[str]]:
    """Pure: ``(result or None, reasons)``. *measured* is None before the
    window of ``MEASURE_AFTER_SPRINTS`` completed sprints closed."""
    if measured is None:
        return None, []
    if baseline.get("tasks", 0) < MIN_TASKS or measured.get("tasks", 0) < MIN_TASKS:
        sizes = f"{baseline.get('tasks', 0)} baseline and {measured.get('tasks', 0)}"
        return UNMEASURED, [f"{sizes} pinned tasks; each side needs {MIN_TASKS}"]
    reasons = []
    if measured["rework_per_task"] > _at(
        baseline["rework_per_task"] + REWORK_TOLERANCE
    ):
        reasons.append(
            f"rework per task {baseline['rework_per_task']} → "
            f"{measured['rework_per_task']} (tolerance {REWORK_TOLERANCE})"
        )
    if measured["blocked_rate"] > _at(baseline["blocked_rate"] + BLOCKED_TOLERANCE):
        reasons.append(
            f"blocked share {baseline['blocked_rate']} → "
            f"{measured['blocked_rate']} (tolerance {BLOCKED_TOLERANCE})"
        )
    if measured["first_attempt_rate"] < _at(
        baseline["first_attempt_rate"] - FIRST_ATTEMPT_TOLERANCE
    ):
        reasons.append(
            f"first-attempt share {baseline['first_attempt_rate']} → "
            f"{measured['first_attempt_rate']} (tolerance {FIRST_ATTEMPT_TOLERANCE})"
        )
    return (REVERTED if reasons else KEPT), reasons


def measure(
    session: Session, row: WorkflowDefinition
) -> tuple[str | None, list[str], dict[str, Any]]:
    """``judge`` over the tasks pinned to *row*; the measurement holds the
    numbers so far (``sprints`` of ``window``) while the window is open."""
    baseline = row.baseline or {}
    after = procedures.completed_sprint_ids(
        session, row.company_id, baseline.get("after_sprint_id") or 0
    )
    window = after[:MEASURE_AFTER_SPRINTS]
    measured = numbers(session, pinned(session, row.id, window))
    closed = len(window) >= MEASURE_AFTER_SPRINTS
    result, reasons = judge(baseline, measured if closed else None)
    measurement = {
        **measured,
        "sprint_ids": window,
        "sprints": len(window),
        "window": MEASURE_AFTER_SPRINTS,
        "min_tasks": MIN_TASKS,
        "tolerances": {
            "rework_per_task": REWORK_TOLERANCE,
            "blocked_rate": BLOCKED_TOLERANCE,
            "first_attempt_rate": FIRST_ATTEMPT_TOLERANCE,
        },
    }
    return result, reasons, measurement
