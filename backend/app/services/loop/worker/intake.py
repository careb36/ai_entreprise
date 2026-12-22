"""The consumer, the claim, the queue markers and dispatch (ADR 0014, intake).

``process_backlog_tasks`` is the worker that ``lifecycle`` starts: it binds
the Developer's tools to this loop, consumes ``task.assign`` as the durable
consumer ``task-worker`` (and ``workspace.delivered`` as ``delivery-results``
when JetStream is on), then runs the review cycle every 30 seconds
(``review._review_cycle``). Each assignment is handled under the task's lock
(``replicas.task_lock``, ``_on_task_assign_held``) by ``_on_task_assign``:

- ``_claim``: the task's context (``task_run._load_task_context``), its queue
  marker cleared, a frozen task kept blocked, a task whose dependencies are
  not done left for later (``dependencies.ready``), a missing workspace daemon
  pausing the sprint (``daemon_gate``), and the conditional claim from ``todo``
  (``replicas.claim_todo``);
- ``task_run._run_claimed_task``: the run itself, up to the handoff to QA;
- ``_record_failure``: a provider out of credit pauses the sprint and puts
  the task back to ``todo``; any other failure blocks it with the error.

Every assignment carries a ``correlation_id`` generated once when the outbox
(or the dispatcher) enqueued it. This module reads it and passes it to the run
unchanged; it never generates a new one for a message it received, so a
redelivery keeps the same id end to end (issue: task-run observability).

The handler records its own failures, so the consumer acknowledges a message
once the handler returns. ``_dispatch_todo_items`` (called by the review cycle)
queues the ``todo`` tasks that can start, once per cooldown
(``_queued_recently``, ``_mark_queued``, ``_clear_queue_marker``).

Moved out of ``task_worker``, which still re-exports these names.
"""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from config import settings
from database import engine
from logging_config import setup_logger
from models import BacklogItem, Sprint
from nats_client import CORRELATION_HEADER, NATSClient
from sqlmodel import Session, select

from services.contracts import text_codes
from services.evidence import delivery_gate
from services.loop import (
    daemon_gate,
    in_flight,
    preconditions,
    replicas,
    run_window_gate,
    sprint_budget,
    sprint_control,
    workflow_engine,
)
from services.loop.worker import (
    board_writes,
    cycle_guard,
    deliver,
    execute,
    review,
    task_run,
)
from services.platform.glassroom import publish_glassroom
from services.tasks import dependencies, task_events, task_projection
from services.tools import developer_tools, mcp_tools

logger = setup_logger("fabrique-task-worker")


def normalize_utc(value: datetime | None) -> datetime | None:
    """A datetime loaded from the database as timezone-aware UTC; ``None`` stays ``None``."""
    if not value:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


DISPATCH_REQUEUE_COOLDOWN_SECONDS = settings.DISPATCH_REQUEUE_COOLDOWN_SECONDS
LAST_AUTONOMOUS_QUEUE_AT: dict[int, datetime] = {}

DELIVERY_QUEUED = delivery_gate.DELIVERY_QUEUED
TASK_ASSIGN_CONSUMER = "task-worker"
DELIVERY_RESULTS_CONSUMER = "delivery-results"
# A task can take several LLM calls, console assistants and a test run; the
# consumer keeps the message claimed while the handler runs, so this only
# bounds how long a crashed worker holds an assignment.
TASK_ASSIGN_ACK_WAIT_SECONDS = 600.0
# The review cycle runs when the worker starts, then after the first tasks
# had time to start, then every settings.REVIEW_CYCLE_SECONDS.
FIRST_REVIEW_PAUSE_SECONDS = 10.0


def _queued_recently(item_id: int, now: datetime) -> bool:
    """Avoid publishing duplicate queue events for the same todo item every review tick."""
    last_dispatched_at = LAST_AUTONOMOUS_QUEUE_AT.get(item_id)
    if not last_dispatched_at:
        return False
    return (
        now - last_dispatched_at
    ).total_seconds() < DISPATCH_REQUEUE_COOLDOWN_SECONDS


def _mark_queued(item_id: int, now: datetime) -> None:
    LAST_AUTONOMOUS_QUEUE_AT[item_id] = now


def _clear_queue_marker(item_id: int) -> None:
    LAST_AUTONOMOUS_QUEUE_AT.pop(item_id, None)


def _correlation_id_of(data: dict[str, Any], msg: Any = None) -> str | None:
    """The correlation id an assignment was enqueued with, read once and kept:
    the payload's, else the message header's (``CORRELATION_HEADER``).

    A message that arrives without one (an older publisher, a hand-published
    event) is run under a generated id so its logs still line up, but a
    message that carries one keeps it byte for byte across redeliveries: the
    consumer never regenerates an id it received.
    """
    headers = getattr(msg, "headers", None) or {}
    for raw in (data.get("correlation_id"), headers.get(CORRELATION_HEADER)):
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


async def bind_daemon_tools(nats_client: NATSClient) -> None:
    """Let the tools a model calls from a thread reach the workspace daemon on
    *nats_client* and the running loop. The task worker calls it, and
    ``lifecycle`` in a process that has the API and no workers: the authors a
    request starts (``planning_reads``) read the project through it too."""
    developer_tools.bind(
        nats_client, asyncio.get_running_loop(), deliver._resolve_workspace_root
    )


async def process_backlog_tasks(nats_client: NATSClient) -> None:
    """
    Background coroutine that subscribes to ``task.assign`` and processes
    each backlog item by invoking the appropriate AI agent.

    The LLM call is offloaded to a thread via ``asyncio.to_thread()`` to keep
    the event loop free for other NATS callbacks and SSE streaming.
    """
    # Durable: assignments published while this worker was down are processed
    # when it starts.  The handler records its own failures on the board, so a
    # message is acknowledged once the handler returns.
    await bind_daemon_tools(nats_client)
    await _consume_assignments(nats_client)
    await _consume_delivery_results(nats_client)

    # Periodic review loop — processes items stuck in in_review or blocked.
    pause = min(FIRST_REVIEW_PAUSE_SECONDS, settings.REVIEW_CYCLE_SECONDS)
    while True:
        try:
            await review._review_cycle(nats_client)
        except Exception:  # Keep the polling loop alive, the first cycle included.
            logger.exception("Review cycle error")
        await asyncio.sleep(pause)
        pause = settings.REVIEW_CYCLE_SECONDS


async def _consume_assignments(nats_client: NATSClient) -> None:
    """``task.assign`` as the durable consumer ``task-worker``."""

    async def _on_task_assign_held_here(msg, data=None):
        await _on_task_assign_held(nats_client, msg, data)

    await nats_client.consume(
        "task.assign",
        TASK_ASSIGN_CONSUMER,
        _on_task_assign_held_here,
        ack_wait_seconds=TASK_ASSIGN_ACK_WAIT_SECONDS,
    )
    logger.info("Task Worker consuming task.assign")


async def _consume_delivery_results(nats_client: NATSClient) -> None:
    """``workspace.delivered`` as ``delivery-results``, only with JetStream."""

    async def _on_delivered(msg, data):
        await deliver._on_delivery_result(nats_client, data)

    # Without JetStream nothing is ever queued, so there are no results either.
    if nats_client.jetstream_enabled:
        await nats_client.consume(
            "workspace.delivered", DELIVERY_RESULTS_CONSUMER, _on_delivered
        )


async def _on_task_assign_held(
    nats_client: NATSClient, msg: Any, data: dict[str, Any] | None = None
) -> None:
    """Held while this replica works on the task: a restarting one leaves it alone."""
    with replicas.task_lock(engine, (data or {}).get("backlog_item_id")) as mine:
        if mine:
            await _on_task_assign(nats_client, msg, data)


async def _on_task_assign(
    nats_client: NATSClient, msg: Any, data_from_nats: dict[str, Any] | None = None
) -> None:
    """One ``task.assign``: claim the task and run it; record a failure on the board."""
    data: dict[str, Any] = {}
    try:
        data = data_from_nats or json.loads(msg.data.decode())
        correlation_id = _correlation_id_of(data, msg) or str(uuid4())
        ctx = await _claim(data, nats_client, correlation_id)
        if not ctx:
            return
        # In flight while it runs: what the Live page's "working" reads.
        with in_flight.running(
            ctx["sprint"].get("id"), ctx["item"].get("id"), ctx["agent"].get("role")
        ):
            await task_run._run_claimed_task(
                nats_client, data.get("backlog_item_id"), ctx
            )
    except Exception as e:  # noqa: BLE001 - _record_failure logs it with its traceback and records it on the board.
        await _record_failure(nats_client, data, e)


async def _claim(
    data: dict[str, Any],
    nats_client: NATSClient | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any] | None:
    """The task's context once this replica claimed it, else nothing."""
    backlog_item_id = data.get("backlog_item_id")
    sprint_id = data.get("sprint_id")

    if not backlog_item_id:
        logger.warning("task.assign message missing backlog_item_id: %s", data)
        return None

    logger.info(
        "Received task.assign: item=%s sprint=%s correlation_id=%s",
        backlog_item_id,
        sprint_id,
        correlation_id,
    )

    ctx = await asyncio.to_thread(task_run._load_task_context, backlog_item_id)
    if not ctx:
        return None
    ctx["correlation_id"] = correlation_id

    item = ctx["item"]
    _clear_queue_marker(item["id"])

    if task_projection.record_from_dict(item).frozen():
        await asyncio.to_thread(task_run._sync_manual_freeze_state, item["id"])
        logger.info("Skipping manually frozen assignment for item=%s", item["id"])
        return None

    # A task that waits for others is queued once they are done.
    if not await asyncio.to_thread(dependencies.ready, engine, item["id"]):
        return None
    # Outside the company's run window the next model turn waits (issue #736).
    if item.get("status") == "todo" and await asyncio.to_thread(
        run_window_gate.hold_task, engine, item["id"]
    ):
        return None
    # A company that runs with tests off or agent code on the host needs an
    # Owner's acknowledgement; without one the sprint pauses (issue #766).
    if item.get("status") == "todo" and await asyncio.to_thread(
        preconditions.hold_task, engine, item["id"]
    ):
        return None
    # No agent turn runs blind: with no workspace daemon the sprint pauses.
    if item.get("status") == "todo" and await daemon_gate.absent(nats_client):
        paused = await asyncio.to_thread(
            daemon_gate.hold, engine, item["id"], "workspace.status: no responders"
        )
        if paused is not None:
            await daemon_gate.publish(nats_client, paused)
        return None
    # A sprint at its budget in money pauses before the next model turn.
    if item.get("status") == "todo":
        budget = await asyncio.to_thread(sprint_budget.hold, engine, item["id"])
        if budget:
            if nats_client is not None:
                await sprint_budget.publish(nats_client, budget)
            if "pause" in budget:
                return None
    # Guard against duplicate task.assign events for the same item: one
    # replica claims it, with a conditional update from todo (issue #328),
    # recorded as its ``claimed`` event (issue #324).
    if item.get("status") != "todo" or not await asyncio.to_thread(
        replicas.claim_todo, engine, item["id"]
    ):
        logger.info(
            "Skipping duplicate assignment for item=%s with status=%s",
            item["id"],
            item.get("status"),
        )
        return None
    # The workflow it runs, pinned at its start; one that cannot run blocks it
    # for a person. A built-in pins nothing (``workflow_engine``).
    if not await asyncio.to_thread(workflow_engine.start_task, engine, item["id"]):
        return None
    return ctx


# A provider that did not answer in time, a proxy that dropped the call (a
# restart), a rate limit or a 5xx: the next attempt may well answer. Each was
# blocking the task for a person (sprint 3, tasks 12 and 15, issue #766).
# So is an answer DeepSeek cut for lack of capacity (the proxy's
# ``answer_cut``, https://api-docs.deepseek.com/api/create-chat-completion).
# A refusal (``content_refused``) or an answer cut for any other reason is
# not: it blocks the task with its named reason.
TRANSIENT_LLM_MARKERS = (
    "upstream_timeout",
    "proxy_connection_lost",
    "llm-proxy unreachable",
    "empty_content",
    "finish_reason=insufficient_system_resource",
    " 429 ",
    " 500 ",
    " 502 ",
    " 503 ",
    " 504 ",
)
TRANSIENT_RETRY_PREFIX = "Transient model failure, queued again"
MAX_TRANSIENT_RETRIES = 3
# A final answer that was only a tool call written as text
# (``mcp_tools.TOOL_CALL_AS_TEXT``): the next attempt opens a new toolbox, a
# fresh tool budget, so the task is queued again once; a second such answer
# blocks it. Both stay on the task's events (the "retried" comment, then the
# block's reason).
TOOL_CALL_AS_TEXT_RETRY_PREFIX = (
    "Final answer was a tool call written as text, queued again with a fresh "
    "tool budget"
)
MAX_TOOL_CALL_AS_TEXT_RETRIES = 1
RETRY_CODES = text_codes.retries(TRANSIENT_RETRY_PREFIX, TOOL_CALL_AS_TEXT_RETRY_PREFIX)


def is_transient_llm_failure(message: str) -> bool:
    return any(marker in f" {message} " for marker in TRANSIENT_LLM_MARKERS)


def _retry_policy(message: str) -> tuple[str, int] | None:
    """The comment prefix that counts this kind of failure's retries and how
    many it gets; ``None`` for a failure that is never retried."""
    if mcp_tools.TOOL_CALL_AS_TEXT in message:
        return TOOL_CALL_AS_TEXT_RETRY_PREFIX, MAX_TOOL_CALL_AS_TEXT_RETRIES
    if is_transient_llm_failure(message):
        return TRANSIENT_RETRY_PREFIX, MAX_TRANSIENT_RETRIES
    return None


def requeue_after_transient_failure(item_id: int, message: str) -> bool:
    """A task whose model call failed transiently goes back to ``todo``, at
    most ``MAX_TRANSIENT_RETRIES`` times, and one whose final answer was a
    tool call written as text once; ``False`` leaves it to be blocked."""
    policy = _retry_policy(message)
    if policy is None:
        return False
    prefix, limit = policy
    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        if item is None:
            return False
        done = sum(
            1
            for c in item.comments or []
            if str(c.get("text") or "").startswith(prefix)
        )
        if done >= limit:
            return False
        task_events.record(
            session,
            item,
            "retried",
            task_events.SYSTEM,
            status="todo",
            text=text_codes.quoting(
                RETRY_CODES[prefix],
                f"{prefix} ({done + 1}/{limit}): ",
                message[:400],
                attempt=done + 1,
                limit=limit,
            ),
        )
        session.commit()
    logger.warning("Model failure on item=%s (%s); queued again", item_id, prefix)
    return True


def blocked_reason(message: str, model_call: bool = True) -> str:
    """The block's text; a tool call written as text after its one retry says so."""
    if not model_call:
        return text_codes.quoting("worker.agent_error", "Agent error: ", message[:500])
    if mcp_tools.TOOL_CALL_AS_TEXT in message:
        message += " (again, after one retry with a fresh tool budget)"
    return text_codes.quoting("worker.model_failed", "", message[:500])


async def _record_failure(
    nats_client: NATSClient, data: dict[str, Any], e: Exception
) -> None:
    """No credit pauses the sprint; a transient model failure queues the task
    again (a few times); any other failure blocks the task with the error."""
    logger.exception(
        "Error processing task.assign (item=%s, correlation_id=%s): %s",
        data.get("backlog_item_id", "?"),
        data.get("correlation_id", "?"),
        e,
    )

    credit = getattr(e, "credit_provider", None)
    if credit and data.get("backlog_item_id") and data.get("sprint_id"):
        # No credit: the sprint pauses and the task waits as todo, so
        # it runs again when a person resumes the sprint.
        await asyncio.to_thread(
            sprint_control.pause_task_for_credit,
            engine,
            data["backlog_item_id"],
            data["sprint_id"],
            credit,
        )
        await sprint_control.publish_credit_pause(
            nats_client, data["sprint_id"], credit
        )
        return

    if (
        isinstance(e, execute.LLMCallError)
        and data.get("backlog_item_id")
        and await asyncio.to_thread(
            requeue_after_transient_failure, data["backlog_item_id"], str(e)
        )
    ):
        return

    # Mark as blocked on failure.
    if data.get("backlog_item_id"):
        try:
            await asyncio.to_thread(
                board_writes._update_item_status,
                data["backlog_item_id"],
                "blocked",
                comment_text=blocked_reason(
                    str(e), isinstance(e, execute.LLMCallError)
                ),
                comment_author="System",
                kind="blocked",
            )
        except Exception:  # noqa: BLE001, S110 - Recovery bookkeeping must not mask the task failure.
            pass

    if data.get("sprint_id"):
        await publish_glassroom(
            nats_client,
            data["sprint_id"],
            {
                "type": "error",
                "semantic_type": "task.error",
                "source": "task_worker",
                "task_id": data.get("backlog_item_id"),
                "task_status": "blocked",
                "correlation_id": data.get("correlation_id"),
                "message": f"❌ Task failed: {str(e)[:200]}",
                "message_key": "glassroom.events.failed",
                "message_params": {"error": str(e)[:200]},
            },
        )


async def _dispatch_todo_items(nats_client: NATSClient) -> None:
    """Find todo items and publish task.assign events for them."""
    # Tasks waiting on one a person must act on are blocked with the reason;
    # those whose wait ended come back to todo, and are queued below.
    with cycle_guard.stage("look at the tasks that wait for others"):
        await asyncio.to_thread(dependencies.settle_active, engine)
    with Session(engine) as session:
        todo_items = session.exec(
            select(BacklogItem).where(BacklogItem.status == "todo")
        ).all()
        histories = task_projection.histories_for(session, list(todo_items))
        now = run_window_gate.utc_now()
        for item_id, item in [(i.id, i) for i in todo_items]:
            async with cycle_guard.task_step(
                session, nats_client, "dispatch", item_id
            ) as step:
                await _dispatch_item(session, nats_client, item, histories, now)
            if step.nats_down:
                break  # nothing can be queued now; the next round tries again


async def _dispatch_item(
    session: Session,
    nats_client: NATSClient,
    item: BacklogItem,
    histories: task_projection.Histories,
    now: datetime,
) -> None:
    """One ``todo`` task: queued on ``task.assign`` when it can start, and what
    keeps it from starting recorded, each commit its own."""
    item_sprint = session.get(Sprint, item.sprint_id)
    if item_sprint is not None and sprint_control.is_halted(item_sprint.status):
        return
    if not dependencies.is_ready(session, item):
        return
    if item_sprint is not None and run_window_gate.gate_task(
        session, item, item_sprint, now
    ):
        session.commit()
        return
    dispatch_time = datetime.now(UTC)
    record = task_projection.record_of(session, item, histories)
    if record.frozen():
        task_events.record(session, item, "blocked", "system", status="blocked")
        session.commit()
        logger.info(
            "Keeping manually frozen todo item=%s blocked during dispatch",
            item.id,
        )
        return

    # Only a delivery since a person's send-back goes to review: the
    # one before it is what the person sent back (issue #766).
    existing_deliverable = record.deliverable(since_send_back=True)
    if existing_deliverable:
        task_events.record(session, item, "recovered", "system", status="in_review")
        session.commit()
        _clear_queue_marker(item.id)
        await publish_glassroom(
            nats_client,
            item.sprint_id,
            {
                "type": "status",
                "semantic_type": "task.recovered",
                "source": "task_worker",
                "agent": "System",
                "role": "System",
                "task_id": item.id,
                "task_status": "in_review",
                "phase": "todo_recovery",
                "task": item.title,
                "message": f"♻️ Recovered todo task with existing deliverable: {item.title} moved to QA review.",
                "message_key": "glassroom.events.recovered_to_review",
                "message_params": {"task": item.title},
                "preview": existing_deliverable[:200],
            },
        )
        logger.info(
            "Recovered todo item=%s to in_review because a deliverable already exists",
            item.id,
        )
        return

    if _queued_recently(item.id, dispatch_time):
        logger.debug("Skipping duplicate autonomous queue publish for item=%s", item.id)
        return

    # Durable: one stored assignment per todo state of the item, even
    # though this runs every review cycle while the worker is busy.
    # The correlation id is generated here, once, and travels with the
    # message so the consumer, the daemon call, verification and the
    # AgentRun it produces all share it.
    updated = normalize_utc(item.updated_at)
    correlation_id = str(uuid4())
    await nats_client.publish(
        "task.assign",
        {
            "agent": item.assignee or "Dev",
            "sprint_id": item.sprint_id,
            "interaction_id": str(uuid4()),
            "backlog_item_id": item.id,
            "correlation_id": correlation_id,
        },
        msg_id=f"assign-{item.id}-{updated.isoformat() if updated else '-'}",
    )
    _mark_queued(item.id, dispatch_time)
    await publish_glassroom(
        nats_client,
        item.sprint_id,
        {
            "type": "status",
            "semantic_type": "task.queued",
            "source": "task_worker",
            "agent": "System",
            "role": "System",
            "task_id": item.id,
            "task_status": "todo",
            "phase": "queued",
            "correlation_id": correlation_id,
            "task": item.title,
            "message": f"📬 Task queued for autonomous execution: {item.title} → {item.assignee or 'Dev'}",
            "message_key": "glassroom.events.queued",
            "message_params": {
                "task": item.title,
                "agent": item.assignee or "Dev",
            },
        },
    )
