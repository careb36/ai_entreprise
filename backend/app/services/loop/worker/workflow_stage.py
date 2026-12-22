"""What a task's pinned workflow decides at the review stage
(``docs/WORKFLOWS.md`` §3.1, §4 and §7.3, slice 3; issue #829).

The review cycle (``review._review_task``) calls ``next_review`` for a
delivery that passed the delivery gate, before QA's review. It answers the
review to run, or ``None`` when the workflow settled the task here:

- **A built-in** (no pin): ``{}`` at once, and QA reviews as today.
- **The notify steps** that follow only steps the delivery gate passed are
  recorded first (``workflow_notify.fire``); they never decide anything.
- **A pin that no longer checks out** (its sha256, or a definition this
  engine cannot run): the task is blocked for a person
  (``workflow_engine.refuse``) and nothing reviews it.
- **A pinned definition with reviews** (slice 5): the review step that
  reads the delivery now, with its role (``review_steps.next_step``: in
  order, no role reviewing its own work; or, slice 7, the ``branches`` of a
  group of reviews side by side); the terminal guard's own rule
  joins the holds the last review's approval meets
  (``review_hold.person_hold``).
- **A pinned definition without a review** (§9 decision 1): the terminal
  guard decides on the latest Verification and the reasons a person must
  accept, read by ``review_hold.person_hold``, the function QA's approval
  meets, and the changes the task does not ask for still open on its branch,
  which QA would have decided one by one (``scope_review``): no reason, the
  task closes ``done`` as ``closed_on_evidence`` (actor ``system``, naming
  the pin and the Verification); any reason, including an unverified
  delivery, and it waits for a person as a ``risk_hold`` a Manager accepts
  or sends back, as after QA's approval.

No model is asked and no claim is read here: the Verifier's record and the
hold check decide.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from logging_config import setup_logger
from models import BacklogItem, Sprint
from nats_client import NATSClient
from sqlmodel import Session

from services.contracts import text_codes, workflows
from services.loop import workflow_engine
from services.loop.worker import (
    close,
    messages,
    record,
    review_hold,
    review_prompt,
    review_steps,
    scope_review,
    workflow_notify,
)
from services.platform.glassroom import publish_glassroom
from services.tasks import task_events
from services.tasks.board import DELIVERY_GATE_AUTHOR

logger = setup_logger("fabrique-task-worker")

HOLD_PREFIX = "Verified delivery with no reviewer in its workflow, waiting for a person to accept it"
CLOSED_PREFIX = "Closed on evidence"
SCOPE_REASON = text_codes.say(
    "reason.scope_open",
    "changes the task does not ask for are open on the task branch, "
    "and no reviewer decides them",
)


async def next_review(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    deliverable: str,
    blocked_ids: set[int],
) -> dict[str, Any] | None:
    """The review to run (``{}`` for a built-in's), or ``None`` when the
    pinned workflow settled the task here."""
    try:
        run = workflow_engine.running(session, item)
        # Past the delivery gate: the notify steps that follow it are due.
        workflow_notify.fire(session, item, sprint, run)
        if run is not None and run["plan"]["has_review"]:
            return {**review_steps.next_step(session, item, sprint, run), "run": run}
    except workflow_engine.CannotRun as error:
        workflow_engine.refuse(session, item, error)
        session.commit()
        blocked_ids.add(item.id)
        await _announce(nats_client, sprint, item, "refused", error.detail)
        return None
    if run is None:
        return {}
    pin = run["pin"]
    held, check = await review_hold.person_hold(
        session, item, sprint, deliverable, False
    )
    reasons = list((check or {}).get("reasons") or []) if held else []
    # The changes the task does not ask for are QA's to decide one by one
    # (``scope_review``): with no reviewer, a person decides them.
    _, branch = await review_prompt.task_branch_view(session, nats_client, item, sprint)
    if scope_review.pending(session, sprint.company_id, item.id, branch)[0]:
        reasons.append(SCOPE_REASON)
    latest = await asyncio.to_thread(
        record._latest_task_verification, sprint.company_id, item.id
    )
    verdict = latest.verdict if latest is not None else None
    reading = workflows.terminal_guard(
        verdict=verdict, has_review=False, review_verdict=None, hold_reasons=reasons
    )
    workflow = workflow_engine.described(pin)
    if reading["decision"] == workflows.GUARD_CLOSE:
        _close(session, item, sprint, pin, workflow, latest)
        await _announce(nats_client, sprint, item, "closed_on_evidence", "")
    else:
        why = reasons or [f"terminal guard: {', '.join(reading['reasons'])}"]
        _hold(session, item, sprint, workflow, why)
        blocked_ids.add(item.id)
        await _announce(nats_client, sprint, item, "awaiting_person", "; ".join(why))
    await close._finalize_sprint_if_ready(nats_client, sprint.id)
    return None


def _close(session, item, sprint, pin, workflow: dict, latest: Any) -> None:
    text = text_codes.say(
        "workflow.closed_on_evidence",
        f"{CLOSED_PREFIX}: workflow {pin.name} v{pin.version} has no review; "
        f"verification {latest.id} is verified and the terminal guard asks no person.",
        name=pin.name,
        version=pin.version,
        verification=latest.id,
    )
    task_events.record(
        session,
        item,
        workflows.CLOSED_ON_EVIDENCE,
        task_events.SYSTEM,
        status="done",
        text=text,
        run_id=latest.agent_run_id,
        verification_id=latest.id,
        payload={"workflow": workflow, "verdict": latest.verdict},
    )
    pin.state, pin.ended_at = (
        workflow_engine.DONE,
        datetime.now(UTC).replace(tzinfo=None),
    )
    session.add(pin)
    session.add(
        messages._message(
            sprint.company_id,
            sprint.id,
            item.id,
            DELIVERY_GATE_AUTHOR,
            DELIVERY_GATE_AUTHOR,
            item.assignee or "Developer",
            "decision",
            text,
        )
    )
    session.commit()
    logger.info("Closed item=%s on evidence under %s", item.id, workflow["name"])


def _hold(session, item, sprint, workflow: dict, reasons: list[str]) -> None:
    text = text_codes.say(
        "hold.no_reviewer",
        f"{HOLD_PREFIX} ({'; '.join(reasons)}). "
        "Mark it done to accept it, or send it back to work.",
        reasons=[text_codes.risk_reason(r) for r in reasons],
    )
    task_events.record(
        session,
        item,
        "risk_hold",
        task_events.SYSTEM,
        status="blocked",
        text=text,
        payload={"workflow": workflow, "reasons": reasons},
        flags=workflow_engine.PERSON_FLAGS,
    )
    session.add(
        messages._message(
            sprint.company_id,
            sprint.id,
            item.id,
            DELIVERY_GATE_AUTHOR,
            DELIVERY_GATE_AUTHOR,
            "Manager",
            "escalation",
            text,
        )
    )
    session.commit()
    logger.info("Held item=%s for a person under %s", item.id, workflow["name"])


_GLASSROOM = {
    "closed_on_evidence": ("agent_complete", "task.closed_on_evidence", "done"),
    "awaiting_person": ("status", "task.awaiting_person", "blocked"),
    "refused": ("error", "task.blocked", "blocked"),
}


async def _announce(
    nats_client: NATSClient, sprint: Sprint, item: BacklogItem, what: str, detail: str
) -> None:
    kind, semantic, status = _GLASSROOM[what]
    await publish_glassroom(
        nats_client,
        sprint.id,
        {
            "type": kind,
            "semantic_type": semantic,
            "source": "task_worker",
            "agent": DELIVERY_GATE_AUTHOR,
            "role": "System",
            "task_id": item.id,
            "task_status": status,
            "phase": "workflow_guard",
            "task": f"Reviewed: {item.title}",
            "message": f"{what.replace('_', ' ').capitalize()}: {item.title}",
            "message_key": f"glassroom.events.workflow_{what}",
            "message_params": {"task": item.title, "detail": detail[:200]},
        },
    )
