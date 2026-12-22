"""The review steps of a pinned workflow, one after another
(``docs/WORKFLOWS.md`` §3.2 and §7.5, slice 5; issue #829).

A work workflow may name more than one ``review``, each by a catalogue role,
in sequence, or side by side since slice 7 (``contracts/workflow_plan``
reads them). The review stage (``workflow_stage.next_review``) asks
``next_step`` which one reads the delivery now:

- **Who reviews.** Each step's role, except that no role reviews its own
  work: a step whose role is the task's assignee goes to the Architect when
  the company hired one, as today's QA review does (``review._reviewer_role``).
  With two reviews or more the rule is strict: a reviewer who is the
  assignee, or two steps that come to one role, cannot run, and the task
  waits for a person (``workflow_engine.CannotRun``, ``review_role``),
  never one review counted twice (NIST SP 800-53 AC-5).
- **Where the task stands.** The steps whose reviewer approved the current
  delivery (``reviewed`` events by that role after the latest ``delivered``
  one) are done; the first that has not is next. A send-back ends the
  attempt, and the next delivery is read by every review again.
- **An approval before the last** (``passed``): the ``reviewed`` event, the
  reviewer's message and a Glassroom event; the task stays ``in_review``
  for the next reviewer. Only the last review's approval meets the hold
  check and the terminal guard (``qa_review``), so no review closes alone.

- **Reviews side by side** (slice 7, ``review_branches``): the step names
  its ``branches``, every review of its group whose reviewer has not
  approved the current delivery, and the ``group`` they join in.

A built-in, or a pinned workflow with one review by QA, runs today's
review: the same reviewer, events and messages (the golden sequences of
§7.3).
"""

from __future__ import annotations

from typing import Any

from logging_config import setup_logger
from models import Agent, BacklogItem, Sprint
from nats_client import NATSClient
from sqlmodel import Session, select

from services.loop import workflow_engine
from services.loop.worker import messages
from services.platform.glassroom import publish_glassroom
from services.tasks import task_events

logger = setup_logger("fabrique-task-worker")

REVIEW_ROLE = "review_role"
# The role a self-review goes to when the company hired it (today's rule).
SUBSTITUTE = "Architect"


def roles(reviews: list[dict], assignee: str | None, architect: bool) -> list[str]:
    """The role that reads the delivery at each review step, in order."""
    out = []
    for step in reviews:
        role = str(step.get("role") or "QA")
        if role == (assignee or "") and architect and role != SUBSTITUTE:
            role = SUBSTITUTE
        out.append(role)
    return out


def hired(session: Session, company_id: int, role: str) -> bool:
    found = session.exec(
        select(Agent.id).where(Agent.company_id == company_id, Agent.role == role)
    ).first()
    return found is not None


def approved_roles(session: Session, item: BacklogItem) -> set[str]:
    """The roles whose review approved the task's current delivery."""
    events = task_events.for_task(session, item.id)
    kinds = [e.event_type for e in events]
    if "delivered" not in kinds:
        return set()
    last = len(kinds) - 1 - kinds[::-1].index("delivered")
    return {
        e.actor
        for e in events[last + 1 :]
        if e.event_type == "reviewed" and (e.payload or {}).get("verdict") == "approved"
    }


def next_step(
    session: Session, item: BacklogItem, sprint: Sprint, run: dict[str, Any]
) -> dict[str, Any]:
    """The review step that reads the delivery now, with its ``role`` and
    whether it is the ``last``; ``CannotRun`` when the rule that no role
    reviews its own work cannot hold."""
    pin, reviews = run["pin"], run["plan"]["reviews"]
    who = roles(reviews, item.assignee, hired(session, sprint.company_id, SUBSTITUTE))
    if len(who) > 1 and (len(set(who)) < len(who) or (item.assignee or "") in who):
        raise workflow_engine.CannotRun(
            REVIEW_ROLE,
            f"its reviews would be read by {', '.join(who)} for a task "
            f"{item.assignee or 'nobody'} delivers: no role reviews its own work, "
            "and a second review is another role's",
            name=pin.name,
            version=pin.version,
        )
    done = approved_roles(session, item) if len(who) > 1 else set()
    index = next((i for i, role in enumerate(who) if role not in done), len(who) - 1)
    groups = [int(r.get("group", i)) for i, r in enumerate(reviews)]
    members = [i for i, g in enumerate(groups) if g == groups[index]]
    step = {
        "key": reviews[index]["key"],
        "role": who[index],
        "index": index,
        "count": len(who),
        "last": groups[index] == max(groups),
        "workflow": workflow_engine.described(pin),
    }
    if len(members) > 1:
        # Reviews side by side (slice 7): every branch whose reviewer has not
        # approved the current delivery runs now; the join is the platform's.
        pending = [i for i in members if who[i] not in done] or members[-1:]
        step["branches"] = [
            {"key": reviews[i]["key"], "role": who[i], "index": i} for i in pending
        ]
        step["group"] = [{"key": reviews[i]["key"], "role": who[i]} for i in members]
    return step


async def passed(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    reviewer: dict[str, Any],
    review: str,
    scope_decisions: list[dict[str, Any]] | None,
    step: dict[str, Any],
) -> None:
    """An approval by a review that is not the last: recorded, and the task
    stays ``in_review`` for the next one. No hold is read and nothing closes."""
    task_events.record(
        session,
        item,
        "reviewed",
        reviewer["role"],
        author=reviewer["name"],
        text=review[:2000],
        payload={
            "verdict": "approved",
            "workflow_step": step["key"],
            "workflow": step["workflow"],
            **({"scope_decisions": scope_decisions} if scope_decisions else {}),
        },
    )
    session.add(
        messages._message(
            sprint.company_id,
            sprint.id,
            item.id,
            reviewer["name"],
            reviewer["role"],
            item.assignee or "Developer",
            "decision",
            review[:2000],
        )
    )
    session.commit()
    await publish_glassroom(
        nats_client,
        sprint.id,
        {
            "type": "status",
            "semantic_type": "task.review_step_approved",
            "source": "task_worker",
            "agent": reviewer["name"],
            "role": reviewer["role"],
            "task_id": item.id,
            "task_status": "in_review",
            "phase": "qa_review",
            "task": f"Reviewed: {item.title}",
            "message": f"{reviewer['name']} approved {item.title}; "
            f"review {step['index'] + 1} of {step['count']}, the next one follows.",
            "message_key": "glassroom.events.review_step_approved",
            "message_params": {
                "agent": reviewer["name"],
                "task": item.title,
                "step": step["index"] + 1,
                "count": step["count"],
            },
            "preview": review[:200],
        },
    )
    logger.info(
        "Review %s of %s approved item=%s; the next review follows",
        step["index"] + 1,
        step["count"],
        item.id,
    )
