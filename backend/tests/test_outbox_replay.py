"""
Operator replay of failed or stuck outbox events (issue: harden async
task-worker observability and failure replay).

Acceptance criteria covered here, each named after its id:

- AC-replay-returns-id: the endpoint returns the replayed event id, resets the
  row to ``pending`` without losing its committed payload or correlation id,
  and only a support admin may call it.
- AC-replay-publishes: a replayed row is due for ``process_outbox`` at once
  (``pending``, ``retry_count`` 0), keeping its message, subject and correlation
  id; a row waiting out its backoff is replayable, a due one is not.
- AC-replay-no-new-task: a replay re-publishes the committed payload only; it
  never creates a second ``BacklogItem`` for the sprint the event was about.

- Delivery: a due row goes through the real ``NATSClient`` to the subject it
  names, with its message id and correlation header, and is marked completed;
  one that cannot be sent is kept for another try, and none is tried while
  NATS is disconnected.

The database is the shared SQLite session; the poller's own query is
PostgreSQL SQL, so these tests check the row state it selects on, and the
delivery tests stand in for the query (``_due``).
"""

import asyncio
import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from config import settings
from fastapi import HTTPException
from models.company import Company
from models.sprint import BacklogItem, OutboxEvent, Sprint
from nats_client import CORRELATION_HEADER, NATSClient
from routers import outbox_admin
from services.integrations import outbox_service
from sqlmodel import select


def _company_sprint_item(session) -> tuple[Company, Sprint, BacklogItem]:
    company = Company(company_name=f"Replay {uuid4().hex[:8]}", autonomy_level=2)
    session.add(company)
    session.commit()
    session.refresh(company)
    sprint = Sprint(company_id=company.id, sprint_name="R", scope_size="S")
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    item = BacklogItem(sprint_id=sprint.id, title="Replayed task", status="todo")
    session.add(item)
    session.commit()
    session.refresh(item)
    return company, sprint, item


def _task_assign_event(
    session, sprint: Sprint, item: BacklogItem, **overrides
) -> OutboxEvent:
    payload = {
        "subject": "task.assign",
        "message": {
            "sprint_id": sprint.id,
            "backlog_item_id": item.id,
            "role": "Dev",
        },
    }
    event = OutboxEvent(
        aggregate_type="backlog_item",
        aggregate_id=str(item.id),
        event_type="nats_publish",
        payload=payload,
        correlation_id=uuid4(),
        **overrides,
    )
    session.add(event)
    session.commit()
    session.refresh(event)
    return event


# ---------------------------------------------------------------------------
# AC-replay-returns-id
# ---------------------------------------------------------------------------


def test_AC_replay_returns_id_resets_a_failed_row(sqlite_session):
    _company, sprint, item = _company_sprint_item(sqlite_session)
    event = _task_assign_event(
        sqlite_session,
        sprint,
        item,
        status="failed",
        retry_count=5,
        processed_at=datetime.now(UTC).replace(tzinfo=None),
    )
    original_payload = event.payload
    correlation_id = event.correlation_id

    replayed = outbox_service.replay_event(sqlite_session, event.id)

    assert replayed.id == event.id
    assert replayed.status == "pending"
    assert replayed.retry_count == 0
    assert replayed.processed_at is None
    # The committed payload and correlation id are untouched.
    assert replayed.payload == original_payload
    assert replayed.correlation_id == correlation_id


def test_AC_replay_returns_id_via_endpoint(sqlite_session, monkeypatch):
    _company, sprint, item = _company_sprint_item(sqlite_session)
    event = _task_assign_event(
        sqlite_session, sprint, item, status="failed", retry_count=5
    )

    # A support admin is authenticated by email.
    monkeypatch.setattr(settings, "SUPPORT_ADMIN_EMAILS", "ops@example.com")
    admin = _User("ops@example.com")

    result = asyncio.run(
        outbox_admin.replay_outbox_event(event.id, session=sqlite_session, user=admin)
    )

    assert result["event_id"] == event.id
    assert result["status"] == "pending"
    assert result["correlation_id"] == str(event.correlation_id)


def test_AC_replay_returns_id_refuses_a_non_admin(sqlite_session, monkeypatch):
    monkeypatch.setattr(settings, "SUPPORT_ADMIN_EMAILS", "ops@example.com")
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    _company, sprint, item = _company_sprint_item(sqlite_session)
    event = _task_assign_event(
        sqlite_session, sprint, item, status="failed", retry_count=5
    )
    stranger = _User("someone@example.com")

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            outbox_admin.replay_outbox_event(
                event.id, session=sqlite_session, user=stranger
            )
        )
    assert excinfo.value.status_code == 403
    # The refused call left the row untouched.
    sqlite_session.expire_all()
    assert sqlite_session.get(OutboxEvent, event.id).status == "failed"


def test_AC_replay_returns_id_refuses_a_completed_row(sqlite_session):
    _company, sprint, item = _company_sprint_item(sqlite_session)
    event = _task_assign_event(
        sqlite_session,
        sprint,
        item,
        status="completed",
        processed_at=datetime.now(UTC).replace(tzinfo=None),
    )

    with pytest.raises(outbox_service.OutboxReplayError) as excinfo:
        outbox_service.replay_event(sqlite_session, event.id)
    assert excinfo.value.kind == "not_replayable"
    sqlite_session.expire_all()
    assert sqlite_session.get(OutboxEvent, event.id).status == "completed"


def test_AC_replay_returns_id_a_missing_event_is_404(sqlite_session):
    with pytest.raises(outbox_service.OutboxReplayError) as excinfo:
        outbox_service.replay_event(sqlite_session, 987654321)
    assert excinfo.value.kind == "not_found"


# ---------------------------------------------------------------------------
# AC-replay-publishes
# ---------------------------------------------------------------------------


def test_AC_replay_publishes_leaves_the_row_due_with_its_message(sqlite_session):
    _company, sprint, item = _company_sprint_item(sqlite_session)
    event = _task_assign_event(
        sqlite_session,
        sprint,
        item,
        status="failed",
        retry_count=5,
        processed_at=datetime.now(UTC).replace(tzinfo=None),
    )

    outbox_service.replay_event(sqlite_session, event.id)

    sqlite_session.expire_all()
    row = sqlite_session.get(OutboxEvent, event.id)
    # What process_outbox selects at once: pending, never retried.
    assert (row.status, row.retry_count, row.processed_at) == ("pending", 0, None)
    assert row.event_type == "nats_publish"
    assert row.payload["subject"] == "task.assign"
    assert row.payload["message"]["backlog_item_id"] == item.id
    assert row.correlation_id == event.correlation_id


def test_AC_replay_publishes_a_row_in_backoff_is_replayable(sqlite_session):
    _company, sprint, item = _company_sprint_item(sqlite_session)
    event = _task_assign_event(
        sqlite_session,
        sprint,
        item,
        status="pending",
        retry_count=3,
        processed_at=datetime.now(UTC).replace(tzinfo=None),
    )

    replayed = outbox_service.replay_event(sqlite_session, event.id)

    assert (replayed.status, replayed.retry_count, replayed.processed_at) == (
        "pending",
        0,
        None,
    )


def test_AC_replay_publishes_a_due_row_is_refused(sqlite_session):
    _company, sprint, item = _company_sprint_item(sqlite_session)
    event = _task_assign_event(sqlite_session, sprint, item, status="pending")

    with pytest.raises(outbox_service.OutboxReplayError) as excinfo:
        outbox_service.replay_event(sqlite_session, event.id)
    assert excinfo.value.kind == "not_replayable"


# ---------------------------------------------------------------------------
# AC-replay-no-new-task
# ---------------------------------------------------------------------------


def test_AC_replay_no_new_task_creates_no_backlog_item(sqlite_session):
    _company, sprint, item = _company_sprint_item(sqlite_session)
    before_items = sqlite_session.exec(
        select(BacklogItem).where(BacklogItem.sprint_id == sprint.id)
    ).all()
    event = _task_assign_event(
        sqlite_session, sprint, item, status="failed", retry_count=5
    )

    outbox_service.replay_event(sqlite_session, event.id)

    sqlite_session.expire_all()
    after_items = sqlite_session.exec(
        select(BacklogItem).where(BacklogItem.sprint_id == sprint.id)
    ).all()
    assert [i.id for i in after_items] == [i.id for i in before_items]
    assert len(after_items) == 1


# ---------------------------------------------------------------------------
# Delivery through the real client
# ---------------------------------------------------------------------------


class _Wire:
    """Stands in for the connection and for JetStream: what the client sent."""

    def __init__(self, error: Exception | None = None):
        self.sent = []
        self.error = error

    async def publish(self, subject, data, headers=None):
        if self.error is not None:
            raise self.error
        self.sent.append((subject, json.loads(data), headers))
        return SimpleNamespace(stream="S", seq=1, duplicate=False)


def _client(*, jetstream: bool = True, error: Exception | None = None):
    client = NATSClient("nats://test")
    client.nc = _Wire(error)
    client.js = _Wire(error) if jetstream else None
    client.watch.connected()
    return client


@pytest.fixture()
def outbox(sqlite_session, monkeypatch):
    """``deliver_due`` on the test's database, its query without the clock."""

    def _due(session, *, publish=True):
        due = select(OutboxEvent).where(OutboxEvent.status == "pending")
        if not publish:
            due = due.where(OutboxEvent.event_type != "nats_publish")
        return list(session.exec(due.order_by(OutboxEvent.id)).all())

    monkeypatch.setattr(outbox_service, "engine", sqlite_session.get_bind())
    monkeypatch.setattr(outbox_service, "_due_events", _due)
    return sqlite_session


def _row(session, event_id) -> OutboxEvent:
    session.expire_all()
    return session.get(OutboxEvent, event_id)


@pytest.mark.parametrize("jetstream", [True, False])
def test_a_due_row_reaches_nats_and_is_completed(outbox, jetstream):
    _company, sprint, item = _company_sprint_item(outbox)
    event = _task_assign_event(outbox, sprint, item)
    event_id, correlation_id = event.id, str(event.correlation_id)
    client = _client(jetstream=jetstream)

    asyncio.run(outbox_service.deliver_due(client))

    message = {
        "sprint_id": sprint.id,
        "backlog_item_id": item.id,
        "role": "Dev",
        "correlation_id": correlation_id,
    }
    headers = {"Nats-Msg-Id": f"outbox-{event_id}", CORRELATION_HEADER: correlation_id}
    used, unused = (client.js, client.nc) if jetstream else (client.nc, None)
    assert used.sent == [("task.assign", message, headers)]
    assert unused is None or unused.sent == []
    row = _row(outbox, event_id)
    assert (row.status, row.retry_count) == ("completed", 0)
    assert row.processed_at is not None


def test_a_row_that_cannot_be_sent_is_tried_again_and_then_failed(outbox):
    _company, sprint, item = _company_sprint_item(outbox)
    event_id = _task_assign_event(outbox, sprint, item).id
    client = _client(error=RuntimeError("refused"))

    seen = []
    for _ in range(6):
        asyncio.run(outbox_service.deliver_due(client))
        row = _row(outbox, event_id)
        seen.append((row.status, row.retry_count))
    assert seen == [("pending", n) for n in range(1, 6)] + [("failed", 6)]


def test_an_outage_of_nats_spends_no_attempt(outbox):
    _company, sprint, item = _company_sprint_item(outbox)
    event_id = _task_assign_event(outbox, sprint, item).id
    client = _client()

    asyncio.run(client.watch.on_disconnected())
    asyncio.run(outbox_service.deliver_due(client))
    row = _row(outbox, event_id)
    assert (row.status, row.retry_count, row.processed_at) == ("pending", 0, None)

    asyncio.run(client.watch.on_reconnected())
    asyncio.run(outbox_service.deliver_due(client))
    assert _row(outbox, event_id).status == "completed"
    assert len(client.js.sent) == 1


def test_a_database_that_hangs_does_not_hold_the_event_loop(outbox, monkeypatch):
    """The outbox's queries wait on its own thread; the loop goes on turning."""
    asked, answer = threading.Event(), threading.Event()

    def _hangs(_session, *, publish=True):
        asked.set()
        answer.wait(10)
        return []

    monkeypatch.setattr(outbox_service, "_due_events", _hangs)

    async def _run():
        round_ = asyncio.create_task(outbox_service.deliver_due(_client()))
        try:
            while not asked.is_set():
                await asyncio.sleep(0.001)
            for _ in range(20):  # the loop serves others meanwhile
                await asyncio.sleep(0)
            assert not round_.done()
        finally:
            answer.set()
        await round_

    asyncio.run(asyncio.wait_for(_run(), timeout=10))


def test_a_round_on_postgres_bounds_its_statements_and_lock_waits():
    ran = []
    connection = SimpleNamespace(execute=lambda statement: ran.append(str(statement)))

    def _session(dialect):
        bind = SimpleNamespace(dialect=SimpleNamespace(name=dialect))
        return SimpleNamespace(get_bind=lambda: bind, connection=lambda: connection)

    outbox_service._bound_statements(_session("sqlite"))
    assert ran == []
    outbox_service._bound_statements(_session("postgresql"))
    assert ran == [
        "SET LOCAL lock_timeout = 5000",
        "SET LOCAL statement_timeout = 30000",
    ]


def test_a_webhook_row_is_posted_off_the_loop(outbox, monkeypatch):
    seen = {}

    async def _deliver(_session, payload, event_id):
        seen.update(payload=payload, id=event_id, thread=threading.current_thread())

    monkeypatch.setattr(outbox_service.webhooks, "deliver", _deliver)
    event = OutboxEvent(
        aggregate_type="company",
        aggregate_id=1,
        event_type=outbox_service.webhooks.EVENT_TYPE,
        payload={"webhook_id": 7},
    )
    outbox.add(event)
    outbox.commit()
    event_id = event.id

    asyncio.run(outbox_service.deliver_due(_client()))

    assert (seen["payload"], seen["id"]) == ({"webhook_id": 7}, event_id)
    assert seen["thread"] is not threading.current_thread()
    assert _row(outbox, event_id).status == "completed"


def test_the_poller_query_leaves_publishes_out_while_nats_is_away():
    from sqlalchemy.dialects import postgresql

    class _Capture:
        def exec(self, statement):
            self.sql = str(
                statement.compile(
                    dialect=postgresql.dialect(),
                    compile_kwargs={"literal_binds": True},
                )
            )
            return SimpleNamespace(all=list)

    session = _Capture()
    outbox_service._due_events(session)
    assert "FOR UPDATE SKIP LOCKED" in session.sql
    assert "INTERVAL '10 seconds'" in session.sql
    assert "nats_publish" not in session.sql
    outbox_service._due_events(session, publish=False)
    assert "outbox_events.event_type != 'nats_publish'" in session.sql


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


class _User:
    """The minimal signed-in user ``require_support_admin`` reads (its email)."""

    def __init__(self, email: str):
        self.id = 1
        self.email = email
        self.full_name = email
        self.password_hash = ""
