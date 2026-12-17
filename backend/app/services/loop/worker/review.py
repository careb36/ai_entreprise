"""The review cycle (ADR 0014, the task worker's review stage).

One replica at a time (``locks.REVIEW_CYCLE``) runs ``_review_cycle``: a dead
replica's tasks go back to ``todo`` first (``replicas.recover_stale``), then
``_review_cycle_body`` advances the board in one session, in these steps:

- ``_review_delivered``: each ``in_review`` task of a running sprint goes
  through ``_review_task``: its reviewer (``_reviewer_of``), a frozen task kept
  blocked, the review retries (``_block_exhausted_reviews``) and a missing
  deliverable (``_block_missing_deliverable``), the delivery gate, evidence
  before opinion (``_send_back_from_delivery_gate``; a platform problem such
  as a test command that found no tests is held for a person instead,
  ``platform_hold``), then QA's review or the pinned workflow's next one
  (``workflow_stage.next_review``, ``qa_review._qa_review``);
- ``_retry_blocked``: a blocked task with a deliverable and no block reason
  goes back to QA (``_recover_to_review``), and one the worker retries is
  queued again (``_requeue_blocked``);
- ``_closing_candidates``: every active sprint with nothing left to move,
  however its last task settled (the worker, or a person's move on the
  board), which then closes (``close._finalize_sprint_if_ready``); last, the
  ``todo`` tasks are dispatched (the intake's ``_dispatch_todo_items``,
  imported when used, since ``intake`` imports this module).
"""

import asyncio
from typing import Any

from database import engine
from logging_config import setup_logger
from models import Agent, BacklogItem, Sprint
from nats_client import NATSClient
from sqlmodel import Session, select

from services.evidence import acceptance, delivery_gate
from services.loop import (
    in_flight,
    platform_hold,
    refuted_undo,
    repeat_delivery,
    replicas,
    run_window_gate,
    sprint_control,
    workflow_engine,
)
from services.loop.worker import close, messages, qa_review, record, workflow_stage
from services.models import model_routing
from services.platform import locks
from services.platform.glassroom import publish_glassroom
from services.tasks import dependencies, task_events, task_projection
from services.tasks.board import DELIVERY_GATE_AUTHOR, SCRUM_MASTER_ROLE

logger = setup_logger("fabrique-task-worker")

MAX_QA_REVIEW_FAILURES = 3


def _intake() -> Any:
    """The intake stage, imported when used (it imports this module)."""
    from services.loop.worker import intake

    return intake


async def _review_cycle(nats_client: NATSClient) -> None:
    """One replica at a time runs the review cycle; the others skip the round (issue #328)."""
    with locks.held(engine, locks.REVIEW_CYCLE) as mine:
        if mine:  # a dead replica's tasks first, so the dispatch below queues them
            await replicas.recover_stale(engine, nats_client)
            await _review_cycle_body(nats_client)


async def _review_cycle_body(nats_client: NATSClient) -> None:
    """
    Periodic cycle that advances the sprint board:
    - ``in_review`` items get reviewed by QA and moved to ``done``.
    - ``blocked`` items get retried once (moved back to ``todo`` for re-dispatch).
    """
    # Items blocked by QA in this same cycle must not be auto-retried below.
    quality_gate_blocked_ids: set[int] = set()

    with Session(engine) as session:
        await _review_delivered(session, nats_client, quality_gate_blocked_ids)
        await _retry_blocked(session, nats_client, quality_gate_blocked_ids)
        closing_candidates = _closing_candidates(session)

    # A sprint whose last open task settled closes now, with its
    # retrospective: blocked for a person in this cycle, or moved to Done or
    # Discarded by a person on the board, which does not close it itself
    # (issue #766). The worker's approvals also close theirs on the spot.
    for sprint_id in closing_candidates:
        await close._finalize_sprint_if_ready(nats_client, sprint_id)

    # Re-dispatch any items that just went back to todo
    await _intake()._dispatch_todo_items(nats_client)


async def _review_delivered(
    session: Session, nats_client: NATSClient, quality_gate_blocked_ids: set[int]
) -> None:
    """Each ``in_review`` task of a running sprint is reviewed (``_review_task``)."""
    # --- Review: in_review → done ---
    in_review = session.exec(
        select(BacklogItem).where(BacklogItem.status == "in_review")
    ).all()
    # Every decision below reads the task's events (one query for all).
    histories = task_projection.histories_for(session, list(in_review))

    for item in in_review:
        sprint = session.get(Sprint, item.sprint_id)
        if not sprint or sprint_control.is_halted(sprint.status):
            continue
        # QA's review is a model turn: outside the run window it waits (#736).
        if run_window_gate.gate_task(session, item, sprint):
            session.commit()
            continue
        await _review_task(
            session, nats_client, item, sprint, histories, quality_gate_blocked_ids
        )


async def _review_task(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    histories: Any,
    quality_gate_blocked_ids: set[int],
) -> None:
    """One delivered task: the checks before QA, the delivery gate, then QA's review."""
    reviewer_dict = _reviewer_of(session, sprint, item)

    task_record = task_projection.record_of(session, item, histories)
    if task_record.frozen():
        task_events.record(session, item, "blocked", "system", status="blocked")
        session.commit()
        logger.info("Skipping QA review for manually frozen item=%s", item.id)
        return

    deliverable = task_record.deliverable()
    # Prevent infinite review loops when QA repeatedly fails.
    qa_review_failures = task_record.review_failures()
    # The pinned workflow's budget (issue #829 slice 5), else today's.
    review_limit = workflow_engine.budget(
        session, item.id, "review_failures", MAX_QA_REVIEW_FAILURES
    )
    if qa_review_failures >= review_limit:
        await _block_exhausted_reviews(
            session, nats_client, item, sprint, reviewer_dict, review_limit
        )
        return

    if not deliverable:
        await _block_missing_deliverable(
            session, nats_client, item, sprint, reviewer_dict
        )
        return

    # Evidence before opinion: a delivery the daemon refuted or never
    # confirmed goes back for rework without asking the QA model.
    gate = await asyncio.to_thread(record._delivery_gate, sprint.company_id, item.id)
    if gate is not None and gate[0] == delivery_gate.DELIVERY_QUEUED:
        # Files are written when the daemon connects; review then.
        return
    if gate is not None and platform_hold.is_platform_problem(gate[0]):
        # The platform's configuration, not the code: held, no rework spent.
        paused = platform_hold.hold(session, item, sprint, *gate)
        quality_gate_blocked_ids.add(item.id)
        await platform_hold.publish(nats_client, sprint, item, gate[0], paused)
        return
    if gate is not None:
        await _send_back_from_delivery_gate(
            session,
            nats_client,
            item,
            sprint,
            task_record,
            gate,
            quality_gate_blocked_ids,
        )
        return

    # A pinned workflow with no review, or one that no longer checks out,
    # decides here; else its next review reads it, a built-in's QA as today.
    step = await workflow_stage.next_review(
        session, nats_client, item, sprint, deliverable, quality_gate_blocked_ids
    )
    if step is None:
        return
    if step:
        reviewer_dict = _reviewer_of(session, sprint, item, step["role"])
    with in_flight.running(
        sprint.id, item.id, reviewer_dict.get("role"), in_flight.REVIEW
    ):
        await qa_review._qa_review(
            session,
            nats_client,
            item,
            sprint,
            reviewer_dict,
            task_record,
            deliverable,
            qa_review_failures,
            quality_gate_blocked_ids,
            step=step,
        )


async def gate_delivered(nats_client: NATSClient, item_id: int) -> bool:
    """The delivery gate at handoff: a delivery the evidence refuted goes back
    now, never waiting in ``in_review`` for the review cycle, which skips a
    paused sprint (sprint 6, task 22: a refuted delivery sat in review while
    the sprint was paused). ``True`` when it was sent back or blocked. A
    queued delivery or a platform problem is left to the cycle, as is a task
    while another replica holds the review cycle (no double send-back)."""
    with locks.held(engine, locks.REVIEW_CYCLE) as mine:
        if not mine:
            return False
        with Session(engine) as session:
            item = session.get(BacklogItem, item_id)
            sprint = session.get(Sprint, item.sprint_id) if item else None
            if item is None or sprint is None or item.status != "in_review":
                return False
            gate = await asyncio.to_thread(
                record._delivery_gate, sprint.company_id, item.id
            )
            if (
                gate is None
                or gate[0] == delivery_gate.DELIVERY_QUEUED
                or platform_hold.is_platform_problem(gate[0])
            ):
                return False
            histories = task_projection.histories_for(session, [item])
            task_record = task_projection.record_of(session, item, histories)
            await _send_back_from_delivery_gate(
                session, nats_client, item, sprint, task_record, gate, set()
            )
            return True


def _reviewer_role(session: Session, sprint: Sprint, item: BacklogItem | None) -> str:
    """QA, or the Architect when QA wrote the task: no role reviews its own work.

    A company with no Architect keeps QA (nobody else is hired to review).
    """
    if item is None or (item.assignee or "") != "QA":
        return "QA"
    architect = session.exec(
        select(Agent.id).where(
            Agent.company_id == sprint.company_id, Agent.role == "Architect"
        )
    ).first()
    return "Architect" if architect is not None else "QA"


def _reviewer_of(
    session: Session, sprint: Sprint, item: BacklogItem | None = None, role=None
) -> dict[str, Any]:
    """The reviewer for *item* (``_reviewer_role``, or a workflow step's *role*)."""
    role = role or _reviewer_role(session, sprint, item)
    reviewer = session.exec(
        select(Agent).where(
            Agent.company_id == sprint.company_id,
            Agent.role == role,
        )
    ).first()
    qa_model = getattr(reviewer, "model", None) or model_routing.company_model(
        session, sprint.company_id, role
    )
    return {
        "role": reviewer.role if reviewer else role,
        "name": reviewer.name if reviewer else role,
        "model": model_routing.resolve_agent_model({"model": qa_model, "role": role}),
        "seniority": reviewer.seniority if reviewer else "Senior",
        "system_prompt": reviewer.system_prompt if reviewer else None,
    }


async def _block_exhausted_reviews(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    reviewer_dict: dict[str, Any],
    limit: int = MAX_QA_REVIEW_FAILURES,
) -> None:
    """A task QA failed to review *limit* times is blocked."""
    task_events.record(
        session,
        item,
        "blocked",
        "system",
        status="blocked",
        payload={"reason": "review retries exhausted"},
    )
    session.commit()

    await publish_glassroom(
        nats_client,
        sprint.id,
        {
            "type": "error",
            "semantic_type": "task.blocked",
            "source": "task_worker",
            "agent": reviewer_dict["name"],
            "role": reviewer_dict["role"],
            "task_id": item.id,
            "task_status": "blocked",
            "phase": "qa_review",
            "task": f"Reviewing: {item.title}",
            "message": f"❌ {reviewer_dict['name']} review failed {limit} times for: {item.title}. Marked as blocked.",
            "message_key": "glassroom.events.review_failed_blocked",
            "message_params": {
                "agent": reviewer_dict["name"],
                "task": item.title,
                "count": limit,
            },
        },
    )

    logger.warning("Review retries exhausted for item=%s; marked blocked", item.id)


async def _block_missing_deliverable(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    reviewer_dict: dict[str, Any],
) -> None:
    """A task in review with no deliverable on its board is blocked."""
    task_events.record(
        session,
        item,
        "blocked",
        "system",
        status="blocked",
        text="QA review aborted: no deliverable found in task comments.",
    )
    session.commit()

    await publish_glassroom(
        nats_client,
        sprint.id,
        {
            "type": "error",
            "semantic_type": "task.blocked",
            "source": "task_worker",
            "agent": reviewer_dict["name"],
            "role": reviewer_dict["role"],
            "task_id": item.id,
            "task_status": "blocked",
            "phase": "qa_review",
            "task": f"Reviewing: {item.title}",
            "message": f"❌ {reviewer_dict['name']} cannot review {item.title}: missing deliverable. Marked as blocked.",
            "message_key": "glassroom.events.missing_deliverable",
            "message_params": {"agent": reviewer_dict["name"], "task": item.title},
        },
    )


# QA's acceptance tests fail before the code by design: telling QA to "fix the
# code" contradicted its task, and in the bench of 2026-11-22 (spec 05, issue
# #774) QA argued with the instruction instead of fixing its tests.
TESTS_FIRST_INSTRUCTION = (
    "Your tests may fail only because the code they test is not written yet "
    "(its import fails): fix each test that fails for any other reason, name "
    "each test after its criterion, and do not write the implementation. "
)


def _code_instruction(item: Any, problem: str) -> str:
    """What a send-back for a code problem asks: QA's acceptance-test task fixes
    its tests, never the code; any other task fixes the code."""
    if problem not in delivery_gate.CODE_PROBLEMS:
        return ""
    if acceptance.is_acceptance_task(item):
        return TESTS_FIRST_INSTRUCTION
    return "Fix the code so the project's checks pass. "


async def _send_back_from_delivery_gate(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    task_record: Any,
    gate: tuple[str, str],
    quality_gate_blocked_ids: set[int],
) -> None:
    """Rework for a delivery the daemon refuted or never confirmed; block after the limit."""
    problem, observation = gate
    previous_gate_reworks = task_record.reworks()
    limit = qa_review.rework_limit(session, sprint.company_id, item.id)
    # The same bytes as the refuted attempt before get the same verdict
    # (``repeat_delivery``): a person looks instead of another attempt.
    same = (
        repeat_delivery.repeated(session, sprint.company_id, item.id)
        if problem in delivery_gate.CODE_PROBLEMS
        else None
    )
    rework = previous_gate_reworks < limit and same is None
    instruction = _code_instruction(item, problem) + (
        refuted_undo.UNDONE_INSTRUCTION
        if refuted_undo.undone(session, sprint.company_id, item.id)
        else qa_review.EDIT_INSTRUCTION
    )
    gate_event = task_events.record(
        session,
        item,
        "reviewed" if rework else "blocked",
        "gate",
        author=DELIVERY_GATE_AUTHOR,
        status="todo" if rework else "blocked",
        text=(
            f"NEEDS WORK: {problem} — {observation}. {instruction}"
            if rework
            else repeat_delivery.blocked_text(problem, same, observation)
            if same
            else f"{problem.capitalize()} after {previous_gate_reworks} "
            f"rework(s) — blocked for manual triage: {observation}"
        ),
    )
    gate_text = gate_event.payload["text"]
    gate_message = messages._message(
        sprint.company_id,
        sprint.id,
        item.id,
        DELIVERY_GATE_AUTHOR,
        DELIVERY_GATE_AUTHOR,
        (item.assignee or "Developer") if rework else SCRUM_MASTER_ROLE,
        "request" if rework else "escalation",
        gate_text,
    )
    session.add(gate_message)
    session.commit()
    if not rework:
        quality_gate_blocked_ids.add(item.id)
        await asyncio.to_thread(
            messages._triage_blocked_task,
            sprint.company_id,
            sprint.id,
            item.id,
            gate_text,
            gate_message.id,
        )
    await publish_glassroom(
        nats_client,
        sprint.id,
        {
            "type": "status" if rework else "error",
            "semantic_type": "task.rework_scheduled" if rework else "task.blocked",
            "source": "task_worker",
            "agent": DELIVERY_GATE_AUTHOR,
            "role": "System",
            "task_id": item.id,
            "task_status": item.status,
            "phase": "delivery_gate",
            "task": f"Reviewed: {item.title}",
            "message": f"🧱 {problem.capitalize()} for {item.title}: {observation}",
            "message_key": "glassroom.events.delivery_gate",
            "message_params": {
                "problem": problem,
                "task": item.title,
                "detail": observation,
            },
        },
    )


async def _retry_blocked(
    session: Session, nats_client: NATSClient, quality_gate_blocked_ids: set[int]
) -> None:
    """Blocked tasks the worker may move again go back to review or to ``todo``."""
    # --- Retry: blocked → todo (one retry only) ---
    blocked = session.exec(
        select(BacklogItem).where(BacklogItem.status == "blocked")
    ).all()
    histories = task_projection.histories_for(session, list(blocked))

    for item in blocked:
        item_sprint = session.get(Sprint, item.sprint_id)
        if item_sprint is not None and sprint_control.is_halted(item_sprint.status):
            continue
        # The list and the histories were read before this loop: a person who
        # sent the task back meanwhile left it in todo, and acting on the old
        # read moved it to review and spent a rework (issue #766).
        session.refresh(item)
        if item.status != "blocked":
            continue
        histories.pop(item.id, None)
        if item.id in quality_gate_blocked_ids:
            continue

        next_step = task_projection.record_of(session, item, histories).next_step()
        if next_step is None or next_step == "frozen":
            continue

        if next_step == "review":
            await _recover_to_review(session, nats_client, item)
            continue

        await _requeue_blocked(session, nats_client, item)

    session.commit()


async def _recover_to_review(
    session: Session, nats_client: NATSClient, item: BacklogItem
) -> None:
    """A blocked task with a deliverable and no explicit block reason goes back to QA."""
    task_events.record(
        session,
        item,
        "recovered",
        "system",
        status="in_review",
        text="Autonomous recovery detected a blocked task with an existing deliverable and no explicit block reason. Returning it to QA review.",
    )

    sprint = session.get(Sprint, item.sprint_id)
    if sprint:
        await publish_glassroom(
            nats_client,
            sprint.id,
            {
                "type": "status",
                "semantic_type": "task.recovered",
                "source": "task_worker",
                "agent": "System",
                "role": "System",
                "task_id": item.id,
                "task_status": "in_review",
                "phase": "blocked_recovery",
                "task": item.title,
                "message": f"♻️ Recovered blocked task with existing deliverable: {item.title} moved back to QA review.",
                "message_key": "glassroom.events.recovered_to_review",
                "message_params": {"task": item.title},
            },
        )

    logger.info(
        "Recovered blocked item=%s back to in_review because a deliverable already exists",
        item.id,
    )


async def _requeue_blocked(
    session: Session, nats_client: NATSClient, item: BacklogItem
) -> None:
    """A blocked task the worker retries goes back to ``todo``."""
    task_events.record(
        session,
        item,
        "retried",
        "system",
        status="todo",
        text="Automatic retry — re-queuing blocked task.",
    )

    sprint = session.get(Sprint, item.sprint_id)
    if sprint:
        await publish_glassroom(
            nats_client,
            sprint.id,
            {
                "type": "status",
                "semantic_type": "task.retry_queued",
                "source": "task_worker",
                "agent": "System",
                "role": "System",
                "task_id": item.id,
                "task_status": "todo",
                "phase": "retry",
                "task": item.title,
                "message": f"🔄 Retrying blocked task: {item.title}",
                "message_key": "glassroom.events.retrying",
                "message_params": {"task": item.title},
            },
        )

    logger.info("Retrying blocked item=%s", item.id)


def _closing_candidates(session: Session) -> list[int]:
    """The active sprints that have settled, worth closing.

    Every active sprint, not only those this cycle touched: a person who moves
    the last open task to Done on the board settles the sprint outside the
    worker, and it stayed active until someone closed it by hand (issue #766).
    A paused, planned or cancelled sprint is not ``active`` and is left alone.
    """
    # Only a sprint with nothing left to move is worth the retrospective.
    active_ids = session.exec(select(Sprint.id).where(Sprint.status == "active")).all()
    closing_candidates = [
        sprint_id
        for sprint_id in active_ids
        if dependencies.sprint_settled(session, sprint_id)
    ]
    session.commit()
    return closing_candidates
