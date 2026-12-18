"""A pinned workflow's ``notify`` steps (``docs/WORKFLOWS.md`` §3.2, §3.4 and
§7.7, slice 5; issue #829).

A ``notify`` step tells the company's webhook that the steps it follows
finished. The loop does not reach the outside world, and it may not import
the ``integrations`` context that does: the engine records a task event and
the webhook outbox delivers it.

- **When.** A notify step fires once per attempt (the task's events since
  its last ``claimed``), at the first point the review stage passes after
  every step it follows finished: ``produce``, ``run_tests`` and ``verify``
  when the delivery passed the delivery gate (``workflow_stage.next_review``
  calls ``fire`` before any review), and a ``review`` when its reviewer
  approved the current delivery (``review`` calls ``fire`` after each
  review). A notify after the ``approve`` step is refused by
  ``contracts/workflow_plan``: it would run when the task closes, which is
  the after-done workflow's (slice 8) and the webhook's ``task_done``.
- **What it records.** A ``notified`` event (actor ``system``) naming the
  pin, the step and the steps it follows: no text, no comment, no status,
  no flag. It never moves, blocks or settles a task, and nothing waits for
  it (§3.4): a step whose ``after`` names a notify step is refused.
- **Delivery.** ``integrations/webhooks`` watches the session for a new
  ``notified`` event and queues a ``workflow_notify`` delivery in the same
  transaction, when the company's webhook is enabled; the outbox posts it
  and retries a failure with backoff, as every other delivery. A failure
  there, or no webhook at all, never reaches the task. The delivery is a
  record, not evidence (§3.2).

A notify that cannot be recorded is logged and dropped: it never stops the
stage that reached it.
"""

from __future__ import annotations

from typing import Any

from logging_config import setup_logger
from models import BacklogItem, Sprint
from sqlmodel import Session

from services.contracts import workflows
from services.loop import workflow_engine
from services.loop.worker import review_steps
from services.tasks import task_events

logger = setup_logger("fabrique-task-worker")

NOTIFIED = "notified"
# The steps a delivery that passed the delivery gate has finished.
PAST_THE_GATE = ("produce", "run_tests", "verify")


def _attempt(session: Session, task_id: int) -> list[Any]:
    events = task_events.for_task(session, task_id)
    starts = [i for i, e in enumerate(events) if e.event_type == "claimed"]
    return events[starts[-1] :] if starts else events


def finished(
    session: Session,
    item: BacklogItem,
    sprint: Sprint,
    plan: dict[str, Any],
    graph: dict[str, Any],
) -> set[str]:
    """The stage steps of *plan* the current delivery has finished, read at
    the review stage: the gate's, and each review whose reviewer approved."""
    types = {s["key"]: s["type"] for s in workflows.steps_of(graph)}
    done = {k for k in plan["order"] if types.get(k) in PAST_THE_GATE}
    reviews = plan["reviews"]
    if reviews:
        architect = review_steps.hired(
            session, sprint.company_id, review_steps.SUBSTITUTE
        )
        who = review_steps.roles(reviews, item.assignee, architect)
        approved = review_steps.approved_roles(session, item)
        done |= {
            s["key"] for s, role in zip(reviews, who, strict=True) if role in approved
        }
    return done


def due(plan: dict[str, Any], done: set[str], fired: set[str]) -> list[dict]:
    """The notify steps that fire now: every step each follows is done, and
    it has not fired in this attempt."""
    return [
        n for n in plan["notify"] if n["key"] not in fired and set(n["after"]) <= done
    ]


def fire(
    session: Session, item: BacklogItem, sprint: Sprint, run: dict[str, Any] | None
) -> list[str]:
    """Record the notify steps of *run* that are due (committed); their keys.
    Nothing for a built-in or a definition without one."""
    if run is None or not run["plan"].get("notify"):
        return []
    pin = run["pin"]
    try:
        if workflows.definition_sha256(pin.graph or {}) != pin.graph_sha256:
            return []  # The stage's own check blocks the task for a person.
        workflow = workflow_engine.described(pin)
        fired = {
            str((e.payload or {}).get("step"))
            for e in _attempt(session, item.id)
            if e.event_type == NOTIFIED
            and ((e.payload or {}).get("workflow") or {}).get("run_id") == pin.id
        }
        done = finished(session, item, sprint, run["plan"], pin.graph or {})
        steps = due(run["plan"], done, fired)
        for step in steps:
            task_events.record(
                session,
                item,
                NOTIFIED,
                task_events.SYSTEM,
                payload={
                    "workflow": workflow,
                    "step": step["key"],
                    "after": step["after"],
                },
            )
        if steps:
            session.commit()
        return [s["key"] for s in steps]
    except Exception:  # A notify never stops the stage that reached it.
        session.rollback()
        logger.warning(
            "Workflow notify not recorded for item=%s", item.id, exc_info=True
        )
        return []
