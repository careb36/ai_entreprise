"""Who decides when a sprint's agents work: start, pause, stop, and no credit.

A sprint runs only while its status is ``active`` (or ``needs_split``):

- ``planned``: created but not started. The New company wizard can leave
  Sprint 0 like this, and ``POST /v1/sprints/{id}/start`` dispatches it.
- ``paused``: a Manager paused it, or the worker did because a model provider
  answered that the account has no credit (``pause_reason`` says which). No
  task is dispatched, reviewed or retried until it is resumed.
- ``cancelled``: a Manager stopped it. Nothing runs again and no follow-up
  sprint opens from it.

The worker asks ``is_halted`` before it dispatches, reviews or retries; an
answer already being written when a sprint is paused is still delivered (it
was paid for) and waits in review until the sprint resumes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from models import BacklogItem, OutboxEvent, Sprint
from nats_client import NATSClient
from sqlmodel import Session, select

from services.contracts import text_codes
from services.platform.glassroom import publish_glassroom
from services.tasks import task_events

PLANNED = "planned"
ACTIVE = "active"
PAUSED = "paused"
CANCELLED = "cancelled"
HALTED_STATUSES = (PLANNED, PAUSED, CANCELLED)
# A company with a sprint in one of these does not get a follow-up sprint
# opened on its own: a paused or planned sprint is still the company's.
OPEN_STATUSES = (ACTIVE, "needs_split", PLANNED, PAUSED)

# The autonomy level at which every approved task waits for a person.
HUMAN_LED_LEVEL = 1
HUMAN_LED_REASON = text_codes.say(
    "reason.human_led", "autonomy level 1: every approved task waits for a person"
)

# Words a provider uses when the account has run out of money or quota, as
# opposed to a transient rate limit.
_CREDIT_WORDS = (
    "insufficient balance",
    "insufficient_balance",
    "insufficient_quota",
    "insufficient credit",
    "credit balance",
    "out of credit",
    "exceeded your current quota",
    "quota exceeded",
    "billing",
    "payment required",
    "resource_exhausted",
)


def is_halted(status: str | None) -> bool:
    return status in HALTED_STATUSES


def credit_failure(result: dict[str, Any]) -> str | None:
    """The provider whose account has no credit, when *result* says so.

    A 402 is always a credit answer; a 429 counts only when its message names
    a quota or balance, since a plain 429 is a rate limit that passes.
    """
    if not result.get("error"):
        return None
    detail = result.get("detail") if isinstance(result.get("detail"), dict) else {}
    status = detail.get("status") or result.get("status_code")
    message = " ".join(
        str(part)
        for part in (detail.get("message"), detail.get("error"), result.get("error"))
        if part
    ).lower()
    provider = str(detail.get("provider") or "llm-proxy")
    if status == 402 or "payment required" in message:
        return provider
    if any(word in message for word in _CREDIT_WORDS):
        return provider
    return None


def credit_reason(provider: str) -> str:
    return text_codes.say(
        "reason.no_credit",
        f"No credit at {provider}: the provider refused the call for lack of "
        "balance or quota. Top up the account, then resume the sprint.",
        provider=provider,
    )


def pause(session: Session, sprint: Sprint, reason: str | None = None) -> bool:
    """Pause *sprint*; ``False`` when it was not running."""
    if sprint.status not in (ACTIVE, "needs_split"):
        return False
    sprint.status = PAUSED
    sprint.pause_reason = None if reason is None else str(reason)
    sprint.pause_code = text_codes.fields(reason) or None
    session.add(sprint)
    return True


def clear_pause(sprint: Sprint) -> None:
    """The reason and its code go together, whenever the sprint stops waiting."""
    sprint.pause_reason = sprint.pause_code = None


def pause_for_credit(session: Session, sprint_id: int, provider: str) -> bool:
    sprint = session.get(Sprint, sprint_id)
    if sprint is None:
        return False
    return pause(session, sprint, credit_reason(provider))


def pause_task_for_credit(
    engine: Any, item_id: int, sprint_id: int, provider: str
) -> None:
    """The worker's answer to a task whose call found no credit.

    The sprint pauses (once, with the reason) and the task goes back to
    ``todo`` with a note, so resuming the sprint runs it again; it is not
    blocked, which would leave it for a person or close the sprint.
    """
    with Session(engine) as session:
        pause_for_credit(session, sprint_id, provider)
        item = session.get(BacklogItem, item_id)
        if item is not None:
            task_events.record(
                session,
                item,
                "paused",
                task_events.SYSTEM,
                status="todo",
                text=text_codes.paused(credit_reason(provider)),
            )
        session.commit()


async def publish_credit_pause(
    nats_client: NATSClient, sprint_id: int, provider: str
) -> None:
    await publish_glassroom(
        nats_client,
        sprint_id,
        {
            "type": "error",
            "semantic_type": "sprint.paused_no_credit",
            "source": "task_worker",
            "task_status": PAUSED,
            "message": f"⏸ {credit_reason(provider)}",
            **text_codes.fields(text_codes.paused(credit_reason(provider))),
        },
    )


def dispatch_todo(session: Session, sprint: Sprint) -> int:
    """Queue every ready ``todo`` item of *sprint* on ``task.assign``; the count.

    One that waits for other tasks (``services.tasks.dependencies``) is queued by
    the worker once they are done.
    """
    from services.tasks import dependencies

    items = [
        item
        for item in session.exec(
            select(BacklogItem).where(
                BacklogItem.sprint_id == sprint.id, BacklogItem.status == "todo"
            )
        ).all()
        if dependencies.is_ready(session, item)
    ]
    for item in items:
        session.add(
            OutboxEvent(
                aggregate_type="backlog_item",
                aggregate_id=str(item.id),
                event_type="nats_publish",
                payload={
                    "subject": "task.assign",
                    "message": {
                        "backlog_item_id": item.id,
                        "interaction_id": str(uuid4()),
                        "agent": item.assignee or "PO",
                        "sprint_id": sprint.id,
                    },
                },
            )
        )
    return len(items)


def stop(session: Session, sprint: Sprint) -> int:
    """Cancel *sprint*: unfinished tasks are blocked with a note; the count."""
    sprint.status = CANCELLED
    clear_pause(sprint)
    session.add(sprint)
    items = session.exec(
        select(BacklogItem).where(
            BacklogItem.sprint_id == sprint.id,
            BacklogItem.status.in_(("todo", "in_progress", "in_review")),  # type: ignore[attr-defined]
        )
    ).all()
    now = datetime.now(UTC)
    for item in items:
        # A Manager decided; the System carries it out and signs the note.
        task_events.record(
            session,
            item,
            "blocked",
            task_events.SYSTEM,
            status="blocked",
            text=text_codes.say(
                "sprint.stopped",
                "Stopped: a Manager stopped the sprint; nothing more runs on it.",
            ),
            payload={"stopped_by": "person"},
            created_at=now.isoformat(),
            company_id=sprint.company_id,
        )
    return len(items)


def needs_person_acceptance(autonomy_level: int | None) -> bool:
    """At the human-led level, an approved task waits for a person to accept it."""
    return (autonomy_level or 2) <= HUMAN_LED_LEVEL


def person_acceptance_reason(
    autonomy_level: int | None, engine: Any, company_id: int, item_id: int
) -> str | None:
    """Why an approved task waits for a person whatever the autonomy level
    allows, or ``None``: the human-led level, or a delivery whose browser
    checks could not run (``browser_smoke.unobserved_reason``), which no
    agent may close on its own."""
    if needs_person_acceptance(autonomy_level):
        return HUMAN_LED_REASON
    from services.evidence import browser_smoke

    reason = browser_smoke.unobserved_reason(engine, company_id, item_id)
    return text_codes.say("reason.browser_unobserved", reason) if reason else None


def workflow_approvers(session: Any, task_id: int | None) -> str | list[str] | None:
    """Who the task's pinned workflow lets accept a held delivery (issue #829
    slice 5, I9): ``person_only``, the Manager policy's accept rules its
    ``approve`` step names, or ``None`` when no pinned step narrows the
    policy (``workflow_engine.approvers``). The Manager agent's inbox reads
    it; only the intersection with the company's policy applies."""
    from services.loop import workflow_engine

    return workflow_engine.approvers(session, task_id)


# --- after-done and sprint workflows (issue #829 slice 8) ---------------------
# The release context runs their steps; what applies, the pin and the check
# before each step are the loop's (``workflow_release``), reached here.


def pin_sprint_workflow(session: Any, sprint_id: int, integration_id: int) -> Any:
    """The sprint workflow's run for the integration job written at the close,
    or ``None`` when no binding names the sprint's close (today's built-in).
    A run that cannot start comes back ``refused``, recorded and audited."""
    from services.loop import workflow_release

    return workflow_release.pin_sprint(session, sprint_id, integration_id)


def pin_due_after_done(session: Any) -> list[int]:
    """Pin the after-done runs of tasks closed ``done`` under a binding of the
    ``done`` point; the new runs' ids (committed)."""
    from services.loop import workflow_release

    return workflow_release.pin_due_after_done(session)


def checked_release_run(session: Any, run: Any) -> dict[str, Any] | None:
    """The plan of an after-done or sprint run, its digest checked again;
    ``None`` when it cannot run (then ended ``refused`` and audited; the
    caller commits)."""
    from services.loop import workflow_release

    return workflow_release.checked(session, run)
