"""
Transactional Outbox processor for reliable NATS message delivery.

Background worker that continuously polls the ``outbox_events`` table for
pending rows and publishes them to NATS, ensuring at-least-once delivery.
For durable subjects (``task.assign``) a row is marked completed only after
JetStream has stored the message, so it reaches the task worker even if the
worker is down at that moment.

Why the outbox pattern?
-----------------------
A naive approach (publish to NATS inside the HTTP handler) risks data loss if
the process crashes after the database transaction commits but before the NATS
message is sent.  The outbox pattern solves this by writing the event to the
database **in the same transaction** as the domain change, then delivering it
asynchronously from here.

Concurrency safety:
-------------------
``SELECT ... FOR UPDATE SKIP LOCKED`` acquires row-level locks so that multiple
worker replicas running in Kubernetes never process the same event simultaneously.

Off the event loop:
-------------------
Every query, the commit and the deliveries that are not NATS publishes run on
``_DATABASE``, a thread of this module's own: a database that hangs holds that
thread and never the workers' loop, and the default executor may be full of
model calls. One thread, so a round never uses its session from two. On
Postgres each statement is bounded by ``STATEMENT_TIMEOUT_MS`` and a wait for
a lock by ``LOCK_TIMEOUT_MS`` (issue #1001).

Correlation:
------------
Each row carries a ``correlation_id`` (a UUID) generated exactly once at
enqueue time. It is never regenerated on retry or redelivery, and it is
distinct from ``Nats-Msg-Id`` which keeps its dedup role. The id rides in the
published header and payload, so the worker can set the same id on its spans
and on the ``AgentRun`` it creates.

Retry policy:
-------------
- Up to 5 delivery attempts per event.
- After 5 failures the row is marked ``"failed"`` and excluded from future polls.
- A ``retry_count`` column tracks the number of failed attempts.
- While NATS is disconnected the ``nats_publish`` rows wait untouched, so an
  outage never spends their attempts; the other kinds go on.

Replay:
-------
``replay_event`` (``POST /v1/admin/outbox-events/{id}/replay``, issue #736)
returns a ``failed`` row, or a ``pending`` row waiting out its backoff, to a
due ``pending`` row: ``retry_count`` 0 and no ``processed_at``. The payload and
the correlation id stay as committed, so the poller republishes the same
message under the same ``Nats-Msg-Id``; nothing that created the row runs again.
"""

import asyncio
import json
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

from database import engine
from logging_config import logger
from metrics import OUTBOX_EVENTS, OUTBOX_LAST_ROUND
from models.sprint import OutboxEvent
from nats_client import CORRELATION_HEADER, NATSClient
from sqlalchemy import case, func, update
from sqlmodel import Session, select, text

from services.integrations import (
    anchoring,
    chat_approvals,
    chat_regressions,
    person_notices,
    webhooks,
)

T = TypeVar("T")

LOCK_TIMEOUT_MS = 5_000
STATEMENT_TIMEOUT_MS = 30_000
_DATABASE = ThreadPoolExecutor(1, thread_name_prefix="outbox")

# A row waits this long, times its failures squared, before the next attempt.
_BACKOFF = "NOW() - (retry_count * retry_count) * INTERVAL '10 seconds'"


def enqueue_outbox_event(
    session: Session,
    event_type: str,
    payload: dict[str, Any],
    *,
    correlation_id: uuid.UUID | None = None,
) -> OutboxEvent:
    """Persist one outbox row and return it, correlation id assigned exactly once.

    Call inside the same transaction as the domain change that triggers the
    publish, so the two commit atomically. A caller that generated the id
    upstream (e.g. when a task.assign is produced) keeps its own value;
    otherwise one is created here.
    """
    event = OutboxEvent(
        event_type=event_type,
        payload=payload,
        correlation_id=correlation_id or uuid.uuid4(),
    )
    session.add(event)
    session.flush()
    logger.debug(
        "Outbox enqueued event_type=%s correlation_id=%s",
        event_type,
        event.correlation_id,
    )
    return event


class OutboxReplayError(Exception):
    """A replay that cannot be done: ``kind`` is ``not_found`` or ``not_replayable``."""

    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


def replay_event(session: Session, event_id: int) -> OutboxEvent:
    """Make outbox row *event_id* due again, commit, and return it.

    A ``failed`` row, or a ``pending`` row that has failed before (so it waits
    for its backoff), becomes ``pending`` with ``retry_count`` 0 and no
    ``processed_at``. A ``completed`` row, or a ``pending`` row that is due
    already, raises ``OutboxReplayError("not_replayable")``.
    """
    event = session.exec(
        select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update()
    ).first()
    if event is None:
        raise OutboxReplayError("not_found", f"Outbox event {event_id} not found")
    stuck = event.status == "pending" and (event.retry_count or 0) > 0
    if event.status != "failed" and not stuck:
        raise OutboxReplayError(
            "not_replayable",
            f"Outbox event {event_id} is {event.status} and due: nothing to replay",
        )
    event.ensure_correlation_id()
    event.status = "pending"
    event.retry_count = 0
    event.processed_at = None
    session.add(event)
    session.commit()
    session.refresh(event)
    logger.info(
        "Outbox event_id=%s replayed correlation_id=%s", event.id, event.correlation_id
    )
    return event


async def _off_loop(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run *fn* on the outbox's own thread."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_DATABASE, partial(fn, *args, **kwargs))


def _bound_statements(session: Session) -> None:
    """Bound each statement of this round's transaction (Postgres only)."""
    if session.get_bind().dialect.name == "postgresql":
        connection = session.connection()
        connection.execute(text(f"SET LOCAL lock_timeout = {LOCK_TIMEOUT_MS}"))
        connection.execute(
            text(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}")
        )


def _due_events(session: Session, *, publish: bool = True) -> list[OutboxEvent]:
    """Up to 10 rows due now, oldest first, locked against other replicas;
    without the ``nats_publish`` ones when *publish* is off."""
    # Row objects, not raw tuples, so correlation_id is available to the
    # publish step without a second round-trip.
    due = select(OutboxEvent).where(
        OutboxEvent.status == "pending",
        (OutboxEvent.retry_count == 0)
        | (OutboxEvent.processed_at.is_(None))
        | (OutboxEvent.processed_at < text(_BACKOFF)),
    )
    if not publish:
        due = due.where(OutboxEvent.event_type != "nats_publish")
    return list(
        session.exec(
            due.order_by(OutboxEvent.created_at)
            .with_for_update(skip_locked=True)
            .limit(10)
        ).all()
    )


async def _deliver(
    session: Session, nats_client: NATSClient, event: OutboxEvent
) -> None:
    """Send one row where its kind goes; raises when it could not. A publish
    needs the loop the bus is connected on; the other kinds read and write
    their own rows, so they run whole on the outbox's thread."""
    if event.event_type == "nats_publish":
        await _publish(nats_client, event)
    else:
        await _off_loop(lambda: asyncio.run(_post(session, event)))


async def _publish(nats_client: NATSClient, event: OutboxEvent) -> None:
    """A ``nats_publish`` row, on its subject."""
    payload: Any = (
        json.loads(event.payload) if isinstance(event.payload, str) else event.payload
    )
    correlation_id = event.ensure_correlation_id()

    subject = payload["subject"]
    message = payload["message"]
    # Stable id travels with the message so the worker can set it on spans
    # and AgentRun. Never regenerate.
    message["correlation_id"] = str(correlation_id)
    logger.info(
        "Outbox dispatching event_id=%s subject=%s sprint_id=%s item_id=%s correlation_id=%s",
        event.id,
        subject,
        message.get("sprint_id"),
        message.get("backlog_item_id"),
        correlation_id,
    )
    # Durable subjects return only once JetStream has stored the message;
    # the id makes a retry after a lost acknowledgement a no-op.
    await nats_client.publish(
        subject,
        message,
        msg_id=f"outbox-{event.id}",
        headers={CORRELATION_HEADER: str(correlation_id)},
    )


async def _post(session: Session, event: OutboxEvent) -> None:
    """A row of any other kind, posted or mailed by the module that owns it."""
    payload: Any = (
        json.loads(event.payload) if isinstance(event.payload, str) else event.payload
    )
    if event.event_type == webhooks.EVENT_TYPE:
        await webhooks.deliver(session, payload, event.id)
    elif event.event_type in anchoring.EVENT_TYPES:
        # Audit anchors (issue #542): taken, posted or timestamped.
        await anchoring.deliver(
            session, event.event_type, payload, event.id, event.retry_count
        )
    elif event.event_type in chat_approvals.EVENT_TYPES:
        await chat_approvals.deliver(session, event.event_type, payload, event.id)
    elif event.event_type in chat_regressions.EVENT_TYPES:
        # Regressions, information only (issue #682).
        await chat_regressions.deliver(session, payload, event.id)
    elif event.event_type in person_notices.EVENT_TYPES:
        # A personal notification's email copy (issue #683).
        await person_notices.deliver_email(session, payload)


def _mark(session: Session, event_id: int | None, **values: Any) -> None:
    """Write a row's outcome, at the database's clock."""
    session.exec(  # type: ignore[call-overload]
        update(OutboxEvent)
        .where(OutboxEvent.id == event_id)
        .values(processed_at=func.now(), **values)
        .execution_options(synchronize_session=False)
    )


async def deliver_due(nats_client: NATSClient) -> None:
    """One round: the due rows sent, each marked ``completed`` or for another try."""
    session = Session(engine)
    try:
        await _off_loop(_bound_statements, session)
        rows = await _off_loop(_due_events, session, publish=nats_client.connected)
        if rows:
            logger.debug("Outbox: processing %d pending event(s)", len(rows))
        for event in rows:
            try:
                await _deliver(session, nats_client, event)
                await _off_loop(_mark, session, event.id, status="completed")
                OUTBOX_EVENTS.labels(outcome="completed").inc()
                logger.debug(
                    "Outbox event_id=%s correlation_id=%s marked completed",
                    event.id,
                    event.correlation_id,
                )
            except Exception as row_e:  # noqa: BLE001 - Retain failed rows for retry without stopping delivery.
                OUTBOX_EVENTS.labels(outcome="error").inc()
                logger.error(
                    "Failed to process outbox event_id=%s correlation_id=%s (retry=%d): %s",
                    event.id,
                    event.ensure_correlation_id(),
                    event.retry_count,
                    row_e,
                    exc_info=True,
                )
                # Increment retry counter; mark as failed after 5 attempts.
                await _off_loop(
                    _mark,
                    session,
                    event.id,
                    retry_count=OutboxEvent.retry_count + 1,
                    status=case(
                        (OutboxEvent.retry_count >= 5, "failed"), else_="pending"
                    ),
                )
        await _off_loop(session.commit)
    finally:
        await _off_loop(session.close)
    OUTBOX_LAST_ROUND.set_to_current_time()


async def process_outbox(nats_client: NATSClient | None) -> None:
    """
    Background coroutine that drains the ``outbox_events`` table into NATS.

    Intended to run for the entire application lifetime as an ``asyncio.Task``
    (started in ``lifecycle._start_workers``).

    Args:
        nats_client: The ``NATSClient`` used for publishing. The loop sleeps
                     and retries until there is one.
    """
    while True:
        # Wait until the NATS client is ready (e.g. after application startup).
        if not nats_client:
            await asyncio.sleep(2)
            continue

        try:
            await deliver_due(nats_client)
        except Exception as e:  # noqa: BLE001 - Keep the outbox polling loop alive across failures.
            logger.error(f"Outbox processor error: {e}")

        # Poll every 2 seconds — keeps end-to-end NATS latency low.
        await asyncio.sleep(2)
