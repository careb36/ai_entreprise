"""Reviews side by side: a fan-out over the current delivery, then a join
(``docs/WORKFLOWS.md`` §3.3 and §7.10, slice 7; issue #829).

A pinned work workflow may place reviews in one ready set
(``contracts/workflow_plan`` gives them one ``group``); ``review_steps.next_step``
names the group's ``branches`` still to answer the current delivery. The
review stage (``review._review_task``) hands them here:

- **The fan-out.** Each branch is its own review session: its reviewer's
  prompt (``review_prompt.build``) and model call
  (``qa_review._call_llm_for_review``), at most ``PARALLEL_REVIEWS`` at once.
  The calls run concurrently; everything that writes runs after them, in the
  group's order, in this one session. An answer that is not a verdict is a
  failed review of that branch (``qa_review._review_failed``), retried at the
  next cycle while the review failures budget lasts.
- **Each verdict recorded.** A branch's verdict is a ``reviewed`` event by its
  reviewer naming its ``workflow_step``, with no status change, and the
  reviewer's message: a claim, kept with the step that asked for it.
- **The join** is the platform's, from those records, never from an agent's
  summary. Any ``NEEDS WORK:`` decides at once, whatever the other branches
  say or whether they answered: the work goes back as today
  (``qa_review._decide``), from the shared rework budget or, per source,
  the budget of the reviewer that asked (one whose budget is spent decides,
  so a spent budget always blocks). Every branch's approval of the current
  delivery, read back from the task's events, completes the join: before
  the last group the next review follows; at the last, the last branch's
  approval meets the hold check and the terminal guard (``_decide``), so no
  branch closes alone. A branch that failed leaves the join open, and the
  next cycle runs only the branches still to answer.

Approvals are committed before the join decides; a send-back is decided
and committed first, then the other branches' verdicts are recorded after
it, so the task is never left in review with a ``NEEDS WORK:`` it did not
act on. Under one shared budget every ``NEEDS WORK:`` of a round is a
rework request and counts. No role reviews its own work:
two reviews by one role are refused at save (``review_role_duplicate``),
and ``review_steps.next_step`` blocks a reviewer that is the assignee for a
person before any branch runs.
"""

from __future__ import annotations

import asyncio
import functools
from typing import Any

from logging_config import setup_logger
from models import BacklogItem, Sprint
from nats_client import NATSClient
from sqlmodel import Session

from services.contracts.workflow_plan import PER_SOURCE
from services.loop import workflow_engine
from services.loop.worker import (
    messages,
    qa_review,
    review_prompt,
    scope_review,
)
from services.platform.glassroom import publish_glassroom
from services.platform.orchestration_metrics import (
    RESULT_NEEDS_WORK,
    classify_review_result,
)
from services.tasks import task_events

logger = setup_logger("fabrique-task-worker")

# At most this many review sessions of one task at once (bounded concurrency;
# the review cycle reviews one task at a time, so this bounds the worker too).
PARALLEL_REVIEWS = 3
APPROVED, NEEDS_WORK = "approved", "needs_work"


def _read(answer: Any, blocks: list[dict[str, Any]]) -> tuple[str, bool, list]:
    """A branch's verdict from its answer; raises for anything but one."""
    if isinstance(answer, BaseException):
        raise answer
    text = (answer or "").strip()
    verdict = classify_review_result(text)
    if verdict is None:
        raise ValueError(
            f"reviewer answered without APPROVED:/NEEDS WORK: — {text[:120]!r}"
        )
    return scope_review.apply(text, verdict == RESULT_NEEDS_WORK, blocks)


async def _fan_out(
    company_id: int, sprint_id: int, item_id: int, calls: list[tuple[dict, str]]
) -> list[Any]:
    """Every branch's model answer (or its exception), in the branches' order."""
    gate = asyncio.Semaphore(PARALLEL_REVIEWS)

    async def one(reviewer: dict[str, Any], prompt: str) -> Any:
        async with gate:
            return await asyncio.to_thread(
                functools.partial(
                    qa_review._call_llm_for_review,
                    reviewer,
                    prompt,
                    company_id=company_id,
                    sprint_id=sprint_id,
                    backlog_item_id=item_id,
                )
            )

    return await asyncio.gather(*(one(r, p) for r, p in calls), return_exceptions=True)


def verdicts(session: Session, item: BacklogItem) -> dict[str, str]:
    """Each reviewer's latest recorded verdict on the current delivery, by
    role: the observations the join reads."""
    events = task_events.for_task(session, item.id)
    kinds = [e.event_type for e in events]
    if "delivered" not in kinds:
        return {}
    last = len(kinds) - 1 - kinds[::-1].index("delivered")
    out: dict[str, str] = {}
    for event in events[last + 1 :]:
        verdict = (event.payload or {}).get("verdict")
        if event.event_type == "reviewed" and verdict in (APPROVED, NEEDS_WORK):
            out[event.actor] = verdict
    return out


def _record(session, item, sprint, branch, reviewer, verdict, step) -> None:
    """A branch's verdict: its event and its message (the caller commits)."""
    text, needs_work, decisions = verdict
    task_events.record(
        session,
        item,
        "reviewed",
        reviewer["role"],
        author=reviewer["name"],
        text=text[:2000],
        payload={
            "verdict": NEEDS_WORK if needs_work else APPROVED,
            "workflow_step": branch["key"],
            "workflow_group": [g["key"] for g in step["group"]],
            "workflow": step["workflow"],
            **({"scope_decisions": decisions} if decisions else {}),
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
            "request" if needs_work else "decision",
            text[:2000],
        )
    )


def _decider(session, item, sprint, task_record, answered: list[tuple]) -> int:
    """Which answered branch decides: the first ``NEEDS WORK:`` whose
    reviewer's budget is spent, else the first ``NEEDS WORK:``, else the
    last approval."""
    asks = [i for i, a in enumerate(answered) if a[2][1]]
    if not asks:
        return len(answered) - 1
    limit = qa_review.rework_limit(session, sprint.company_id, item.id)
    for i in asks:
        name = answered[i][1]["name"]
        if (
            workflow_engine.record_for(session, item.id, task_record, name).reworks()
            >= limit
        ):
            return i
    return asks[0]


async def run(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    reviewers: list[dict[str, Any]],
    task_record: Any,
    deliverable: str,
    failures: int,
    blocked_ids: set[int],
    step: dict[str, Any],
) -> None:
    """The group's branches still to answer review the delivery side by
    side; the platform joins their recorded verdicts."""
    branch_view, reply = await review_prompt.task_branch_view(
        session, nats_client, item, sprint
    )
    blocks, overflow = scope_review.pending(session, sprint.company_id, item.id, reply)
    # The project's instruction files and today's date, as QA's prompt ends.
    context = await review_prompt.project_context(nats_client, item, sprint)
    calls = []
    for reviewer in reviewers:
        prompt = review_prompt.build(
            session, item, sprint, reviewer, deliverable, failures, branch_view, blocks
        )
        calls.append((reviewer, prompt + context))
        await _announce(nats_client, sprint, item, reviewer, "started", step)
    answers = await _fan_out(sprint.company_id, sprint.id, item.id, calls)
    answered = []
    for branch, reviewer, answer in zip(
        step["branches"], reviewers, answers, strict=True
    ):
        try:
            answered.append((branch, reviewer, _read(answer, blocks)))
        except Exception as error:  # one branch's failure is its own
            logger.warning(
                "Review branch %s of item=%s has no verdict",
                branch.get("key"),
                item.id,
                exc_info=True,
            )
            await qa_review._review_failed(
                session, nats_client, item, sprint, reviewer, error
            )
    if not answered:
        return
    index = _decider(session, item, sprint, task_record, answered)
    branch, reviewer, verdict = answered[index]
    roles = {g["role"] for g in step["group"]}
    seen = verdicts(session, item)
    seen.update({r["role"]: NEEDS_WORK if v[1] else APPROVED for _, r, v in answered})
    joined = verdict[1] or (
        step["last"] and all(seen.get(r) == APPROVED for r in roles)
    )
    others = [a for i, a in enumerate(answered) if i != index or not joined]
    try:
        if not verdict[1]:
            # Approvals first: they never take the delivery out of review.
            for b, r, v in others:
                _record(session, item, sprint, b, r, v, step)
            session.commit()
            for _, r, _v in others:
                await _announce(nats_client, sprint, item, r, "approved", step)
        if not joined:
            return
        join = {
            "step": branch["key"],
            "group": [g["key"] for g in step["group"]],
            "verdicts": {g["key"]: seen.get(g["role"]) for g in step["group"]},
            "workflow": step["workflow"],
        }
        # A send-back is decided and committed before the other branches'
        # verdicts follow it, so it is never left half done; under one shared
        # budget each of this round's requests counts (``_Counted``).
        asks = sum(1 for _, _, v in others if v[1]) if verdict[1] else 0
        if workflow_engine.rework_counting(session, item.id) == PER_SOURCE:
            asks = 0
        budget = workflow_engine.record_for(
            session, item.id, task_record, reviewer["name"]
        )
        await qa_review._decide(
            session,
            nats_client,
            item,
            sprint,
            reviewer,
            _Counted(budget, asks),
            deliverable,
            (*verdict, overflow),
            blocked_ids,
            join=join,
        )
        if verdict[1]:
            for b, r, v in others:
                _record(session, item, sprint, b, r, v, step)
            session.commit()
    except Exception as error:  # a failed join is a failed review
        logger.exception("Reviews side by side of item=%s did not join", item.id)
        session.rollback()
        await qa_review._review_failed(
            session, nats_client, item, sprint, reviewer, error
        )
        return
    logger.info("Reviews side by side of item=%s joined: %s", item.id, join["verdicts"])


class _Counted:
    """A task record whose ``reworks`` adds this round's other requests."""

    def __init__(self, record: Any, extra: int):
        self._record, self._extra = record, extra

    def reworks(self) -> int:
        return self._record.reworks() + self._extra

    def __getattr__(self, name: str) -> Any:
        return getattr(self._record, name)


async def _announce(nats_client, sprint, item, reviewer, what: str, step) -> None:
    key = "review_started" if what == "started" else "review_branch_approved"
    await publish_glassroom(
        nats_client,
        sprint.id,
        {
            "type": "agent_start" if what == "started" else "status",
            "semantic_type": f"task.{key}",
            "source": "task_worker",
            "agent": reviewer["name"],
            "role": reviewer["role"],
            "task_id": item.id,
            "task_status": "in_review",
            "phase": "qa_review",
            "task": f"Reviewing: {item.title}",
            "message": (
                f"{reviewer['name']} is reviewing {item.title}"
                if what == "started"
                else f"{reviewer['name']} approved {item.title}"
            )
            + f" ({len(step['group'])} reviews side by side; the platform joins them)",
            "message_key": f"glassroom.events.{key}",
            "message_params": {
                "agent": reviewer["name"],
                "task": item.title,
                "count": len(step["group"]),
            },
        },
    )
