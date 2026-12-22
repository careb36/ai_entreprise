"""The delivery gate's send-back (ADR 0014, the task worker's review stage):
evidence before opinion.

A delivery the daemon refuted or never confirmed goes back for rework
without asking the QA model (``_send_back_from_delivery_gate``), until the
rework budget is spent; then it is blocked for a person and escalated to the
ScrumMaster's triage. The same bytes as a refuted attempt before get the
same verdict (``repeat_delivery``): a person looks instead of another
attempt. What a send-back asks for depends on the task: QA's acceptance-test
task fixes its tests, never the code (``_code_instruction``).

The budget is the task's (``qa_review.rework_limit``); what the gate has
spent of it is ``workflow_engine.reworks``: every cause's send-backs, or,
when the pinned workflow counts rework per source (issue #829, slice 5),
only the gate's own. Moved out of ``review`` (its 600-line limit), which
still re-exports these names.
"""

import asyncio
from typing import Any

from models import BacklogItem, Sprint
from nats_client import NATSClient
from sqlmodel import Session

from services.contracts import text_codes
from services.evidence import acceptance, delivery_gate
from services.loop import refuted_undo, repeat_delivery, workflow_engine
from services.loop.worker import messages, qa_review
from services.platform.glassroom import publish_glassroom
from services.tasks import task_events
from services.tasks.board import DELIVERY_GATE_AUTHOR, SCRUM_MASTER_ROLE

# QA's acceptance tests fail before the code by design: telling QA to "fix the
# code" contradicted its task, and in the bench of 2026-11-22 (spec 05, issue
# #774) QA argued with the instruction instead of fixing its tests.
TESTS_FIRST_INSTRUCTION = text_codes.say(
    "instruction.tests_first",
    "Your tests may fail only because the code they test is not written yet "
    "(its import fails): fix each test that fails for any other reason, name "
    "each test after its criterion, and do not write the implementation. ",
)
FIX_CODE_INSTRUCTION = text_codes.say(
    "instruction.fix_code", "Fix the code so the project's checks pass. "
)


def _code_instruction(item: Any, problem: str) -> str:
    """What a send-back for a code problem asks: QA's acceptance-test task fixes
    its tests, never the code; any other task fixes the code."""
    if problem not in delivery_gate.CODE_PROBLEMS:
        return ""
    if acceptance.is_acceptance_task(item):
        return TESTS_FIRST_INSTRUCTION
    return FIX_CODE_INSTRUCTION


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
    previous_gate_reworks = workflow_engine.reworks(
        session, item.id, task_record, DELIVERY_GATE_AUTHOR
    )
    limit = qa_review.rework_limit(session, sprint.company_id, item.id)
    # The same bytes as the refuted attempt before get the same verdict
    # (``repeat_delivery``): a person looks instead of another attempt.
    same = (
        repeat_delivery.repeated(session, sprint.company_id, item.id)
        if problem in delivery_gate.CODE_PROBLEMS
        else None
    )
    rework = previous_gate_reworks < limit and same is None
    asked = [
        _code_instruction(item, problem),
        refuted_undo.UNDONE_INSTRUCTION
        if refuted_undo.undone(session, sprint.company_id, item.id)
        else qa_review.EDIT_INSTRUCTION,
    ]
    named = text_codes.problem(problem)
    gate_event = task_events.record(
        session,
        item,
        "reviewed" if rework else "blocked",
        "gate",
        author=DELIVERY_GATE_AUTHOR,
        status="todo" if rework else "blocked",
        text=(
            text_codes.say(
                "gate.delivery_rework",
                f"NEEDS WORK: {problem} — {observation}. {''.join(asked)}",
                quote=observation,
                problem=named,
                instruction=[a for a in asked if a],
            )
            if rework
            else repeat_delivery.blocked_text(problem, same, observation)
            if same
            else text_codes.say(
                "gate.delivery_blocked",
                f"{problem.capitalize()} after {previous_gate_reworks} "
                f"rework(s) — blocked for manual triage: {observation}",
                quote=observation,
                count=previous_gate_reworks,
                problem=named,
            )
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
                "problem": text_codes.nested(named),
                "task": item.title,
                "detail": observation,
            },
        },
    )
