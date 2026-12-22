"""A person's send-back is not undone by the blocked-task recovery (issue #766).

After phase 0 the owner sent tasks 17 and 18 back to work; ten seconds later
the review cycle "recovered" them to review and the gate judged their old
delivery again, spending a rework of the new attempt's budget. The cycle's
session still held them as ``blocked``, and ``next_step`` read the delivery
from before the send-back as one to review.

The last section is the other recovery that must stop (issue #901): a task
returned to todo ``TASK_RECOVERY_LIMIT`` times with no progress between is
blocked for a person, not redispatched forever; one task's error never stops
the review cycle (``worker/cycle_guard``), and a task that keeps failing in it
waits for a person too. A task queued twice runs once.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import nats.errors
import pytest
import test_replicas
from models import BacklogItem
from nats_client import CORRELATION_HEADER
from services.loop import replicas
from services.loop.worker import cycle_guard, intake, task_run
from services.loop.worker import review as worker_review
from services.tasks import board, task_events, task_projection
from sqlmodel import Session
from test_task_event_decisions import (
    DELIVERABLE,
    _company,
    _FakeNATS,
    _item,
    _sprint,
    db,  # noqa: F401 - the fixture
)


def _blocked_with_a_delivery(db):  # noqa: F811
    item = _item(db, _sprint(db, _company(db)))
    task_events.record(
        db,
        item,
        "delivered",
        "Developer",
        author="Dev",
        text=DELIVERABLE,
        status="in_review",
    )
    task_events.record(
        db,
        item,
        "blocked",
        "system",
        author="System",
        text="Stalled delivery",
        status="blocked",
    )
    db.commit()
    db.refresh(item)
    return item


def test_a_delivery_before_a_send_back_is_not_reviewed_again(db):  # noqa: F811
    item = _blocked_with_a_delivery(db)
    record = task_projection.record_of(db, item)
    assert record.next_step() == "review"

    task_events.record(
        db,
        item,
        "sent_back",
        task_events.PERSON,
        text="Sent back to work by a person: try again",
        status="todo",
    )
    task_events.record(
        db,
        item,
        "blocked",
        "system",
        author="System",
        text="Stalled again",
        status="blocked",
    )
    db.commit()
    db.refresh(item)
    assert task_projection.record_of(db, item).next_step() != "review"
    # The board's reading of the comments says the same.
    assert board.blocked_item_next_step(item.comments, item.assignee) != "review"


def test_a_send_back_during_the_cycle_is_not_undone(db, monkeypatch):  # noqa: F811
    """The person sends the task back after the cycle listed the blocked
    tasks and read their histories, before it reaches this one."""
    item = _blocked_with_a_delivery(db)
    real = worker_review.sprint_control.is_halted

    def send_back_now(status):
        with Session(db.get_bind()) as person:
            fresh = person.get(BacklogItem, item.id)
            if fresh.status == "blocked":
                task_events.record(
                    person,
                    fresh,
                    "sent_back",
                    task_events.PERSON,
                    text="Sent back to work by a person: again",
                    status="todo",
                )
                person.commit()
        return real(status)

    monkeypatch.setattr(worker_review.sprint_control, "is_halted", send_back_now)
    asyncio.run(worker_review._retry_blocked(db, _FakeNATS(), set()))

    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "todo"
    kinds = [e.event_type for e in task_events.for_task(db, item.id)]
    assert "recovered" not in kinds


def test_the_dispatcher_does_not_send_an_old_delivery_back_to_review(db):  # noqa: F811
    """Task 18 after its edit: in To do with the delivery the person sent
    back, the dispatcher moved it to review instead of queuing it."""
    from services.loop.worker import intake

    item = _blocked_with_a_delivery(db)
    task_events.record(
        db,
        item,
        "sent_back",
        task_events.PERSON,
        text="Sent back to work by a person: narrowed",
        status="todo",
    )
    db.commit()

    asyncio.run(intake._dispatch_todo_items(_FakeNATS()))

    db.expire_all()
    assert db.get(BacklogItem, item.id).status != "in_review"
    kinds = [e.event_type for e in task_events.for_task(db, item.id)]
    assert "recovered" not in kinds


def test_a_board_move_with_the_persons_comment_does_not_recover_the_old_delivery(
    db,  # noqa: F811
):
    """Task 20 of the #780 rerun: moved to To do with a comment, it was a
    plain "moved", so the dispatcher sent the old delivery to review."""
    from services.loop import board_moves
    from services.loop.worker import intake

    item = _blocked_with_a_delivery(db)
    _starts, comment = board_moves.prepare(None, item, "todo", "Rerun after the fix")
    task_events.record(
        db,
        item,
        task_events.person_kind("todo", comment),
        task_events.PERSON,
        status="todo",
        text=comment,
    )
    db.commit()

    asyncio.run(intake._dispatch_todo_items(_FakeNATS()))

    db.expire_all()
    kinds = [e.event_type for e in task_events.for_task(db, item.id)]
    assert "sent_back" in kinds
    assert "recovered" not in kinds
    assert db.get(BacklogItem, item.id).status != "in_review"


def test_a_delivery_after_the_send_back_still_goes_to_review(db):  # noqa: F811
    """A worker that stopped after delivering the new attempt: its delivery
    is reviewed, as before."""
    from services.loop.worker import intake

    item = _blocked_with_a_delivery(db)
    task_events.record(
        db,
        item,
        "sent_back",
        task_events.PERSON,
        text="Sent back to work by a person: narrowed",
        status="todo",
    )
    task_events.record(
        db,
        item,
        "delivered",
        "Developer",
        author="Dev",
        text=DELIVERABLE,
        status="todo",
    )
    db.commit()

    asyncio.run(intake._dispatch_todo_items(_FakeNATS()))

    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "in_review"


# --- a task that takes its backend down every run (issue #901) ----------------

engine = test_replicas.engine  # the fixture: its own file-backed database


def _crash_and_recover(engine, item_id):
    """A worker claims the task and dies before any progress; a survivor recovers it."""
    assert replicas.claim_todo(engine, item_id)
    return replicas.recover_inflight(engine)


def test_a_task_recovered_too_often_without_progress_is_blocked_for_a_person(
    engine,
    monkeypatch,
):
    monkeypatch.setattr(replicas.settings, "TASK_RECOVERY_LIMIT", 2)
    sprint_id = test_replicas._sprint(
        engine, test_replicas._company(engine), items=("todo",)
    )
    item_id = test_replicas._items(engine, sprint_id)[0].id

    assert [r["id"] for r in _crash_and_recover(engine, item_id)] == [item_id]
    assert [r["id"] for r in _crash_and_recover(engine, item_id)] == [item_id]
    assert _crash_and_recover(engine, item_id) == []

    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        assert item.status == "blocked"
        assert item.comments[-1]["text"] == replicas.CRASH_LOOP_NOTE.format(count=2)
        record = task_projection.record_of(session, item)
        assert record.waits_for_a_person("blocked")
        assert board.blocked_item_next_step(item.comments, item.assignee) is None


def test_progress_between_recoveries_starts_the_count_again(engine):
    sprint_id = test_replicas._sprint(
        engine, test_replicas._company(engine), items=("todo",)
    )
    item_id = test_replicas._items(engine, sprint_id)[0].id
    for _ in range(3):
        _crash_and_recover(engine, item_id)
    with Session(engine) as session:
        events = task_events.for_task(session, item_id)
        assert replicas.recoveries_without_progress(events) == 3
        item = session.get(BacklogItem, item_id)
        # A person moves it, or a delivery lands: that is progress.
        task_events.record(
            session, item, "delivered", "Developer", author="Dev", text=DELIVERABLE
        )
        session.commit()
        assert (
            replicas.recoveries_without_progress(task_events.for_task(session, item_id))
            == 0
        )


# --- one task's error is its own ----------------------------------------------


def _tasks(engine, *statuses):
    """A task of each status, each in its own company's sprint."""
    ids = []
    for status in statuses:
        sprint_id = test_replicas._sprint(
            engine, test_replicas._company(engine), items=(status,)
        )
        ids.append(test_replicas._items(engine, sprint_id)[0].id)
    return ids


def _status(engine, item_id):
    with Session(engine) as session:
        return session.get(BacklogItem, item_id).status


def _queued(nats_client):
    return [
        payload["backlog_item_id"]
        for subject, payload in nats_client.published
        if subject == "task.assign"
    ]


def _failing_review(monkeypatch, broken, error):
    """``_review_task`` that leaves *broken* half written and raises; the
    others' ids, as they are reviewed."""
    reviewed = []

    async def review_task(session, nats_client, item, *_args):
        if item.id == broken:
            task_events.record(session, item, "note", "system", text="half written")
            raise error
        reviewed.append(item.id)

    monkeypatch.setattr(worker_review, "_review_task", review_task)
    return reviewed


def test_a_review_that_raises_leaves_the_others_reviewed_and_dispatched(
    engine, monkeypatch, caplog
):
    broken, other, todo = _tasks(engine, "in_review", "in_review", "todo")
    reviewed = _failing_review(monkeypatch, broken, RuntimeError("boom"))
    nats_client = _FakeNATS()

    asyncio.run(worker_review._review_cycle(nats_client))

    assert reviewed == [other]
    assert _queued(nats_client) == [todo]
    assert f"review of item={broken} failed (1 in a row)" in caplog.text
    assert _status(engine, broken) == "in_review"
    with Session(engine) as session:  # rolled back: nothing half written
        assert not session.get(BacklogItem, broken).comments


def test_a_task_that_keeps_failing_waits_for_a_person(engine, monkeypatch):
    [broken] = _tasks(engine, "in_review")
    _failing_review(monkeypatch, broken, RuntimeError("boom"))
    nats_client = _FakeNATS()

    for expected in ("in_review", "in_review", "blocked"):
        asyncio.run(worker_review._review_cycle(nats_client))
        assert _status(engine, broken) == expected

    with Session(engine) as session:
        item = session.get(BacklogItem, broken)
        assert "RuntimeError: boom" in item.comments[-1]["text"]
        assert task_projection.record_of(session, item).waits_for_a_person("blocked")
        assert board.blocked_item_next_step(item.comments, item.assignee) is None
    # And stays there: no later cycle takes it back.
    asyncio.run(worker_review._review_cycle(nats_client))
    assert _status(engine, broken) == "blocked"
    assert not cycle_guard.FAILURES


@pytest.mark.parametrize("error", [nats.errors.TimeoutError(), ConnectionError("x")])
def test_an_outage_never_blocks_a_task(engine, monkeypatch, error):
    [waiting] = _tasks(engine, "in_review")
    _failing_review(monkeypatch, waiting, error)
    for _ in range(cycle_guard.FAILURE_LIMIT + 1):
        asyncio.run(worker_review._review_cycle(_FakeNATS()))
    assert _status(engine, waiting) == "in_review"


def test_a_retry_that_raises_keeps_what_the_others_did(engine, monkeypatch):
    first, broken, last = _tasks(engine, "blocked", "blocked", "blocked")
    requeue = worker_review._requeue_blocked
    with Session(engine) as session:
        for item_id in (first, broken, last):
            task_events.record(
                session,
                session.get(BacklogItem, item_id),
                "blocked",
                "system",
                status="blocked",
                text="Agent error: it stopped",
            )
        session.commit()

    async def one_raises(session, nats_client, item):
        await requeue(session, nats_client, item)
        if item.id == broken:
            raise RuntimeError("boom")

    monkeypatch.setattr(worker_review, "_requeue_blocked", one_raises)
    nats_client = _FakeNATS()
    before = {i: _status(engine, i) for i in (first, broken, last)}
    asyncio.run(worker_review._review_cycle(nats_client))

    assert set(before.values()) == {"blocked"}
    assert _status(engine, broken) == "blocked"
    assert _queued(nats_client) == [first, last]


@pytest.mark.parametrize(
    "stage", ["_review_delivered", "_retry_blocked", "_closing_candidates"]
)
def test_dispatch_runs_whatever_stage_failed(engine, monkeypatch, stage):
    [todo] = _tasks(engine, "todo")

    def fails(*_args):
        raise RuntimeError("boom")

    monkeypatch.setattr(worker_review, stage, fails)
    monkeypatch.setattr(worker_review.replicas, "recover_stale", fails)
    nats_client = _FakeNATS()
    asyncio.run(worker_review._review_cycle(nats_client))
    assert _queued(nats_client) == [todo]


def test_a_dispatch_that_raises_leaves_the_others_queued(engine, monkeypatch):
    broken, other = _tasks(engine, "todo", "todo")
    is_ready = intake.dependencies.is_ready

    def one_raises(session, item):
        if item.id == broken:
            raise KeyError("depends_on")
        return is_ready(session, item)

    monkeypatch.setattr(intake.dependencies, "is_ready", one_raises)
    nats_client = _FakeNATS()
    asyncio.run(intake._dispatch_todo_items(nats_client))
    assert _queued(nats_client) == [other]


def test_a_recovery_that_raises_leaves_the_others_recovered(engine, monkeypatch):
    broken, other = _tasks(engine, "in_progress", "in_progress")
    crash_looping = replicas._crash_looping

    def one_raises(session, item):
        if item.id == broken:
            raise RuntimeError("boom")
        return crash_looping(session, item)

    monkeypatch.setattr(replicas, "_crash_looping", one_raises)
    assert [r["id"] for r in replicas.recover_inflight(engine)] == [other]


def test_an_error_in_the_first_cycle_does_not_end_the_worker(monkeypatch, caplog):
    cycles, pauses = [], []

    async def cycle(_nats):
        cycles.append(1)
        if len(cycles) == 1:
            raise RuntimeError("boom at boot")

    async def pause(seconds):
        pauses.append(seconds)
        if len(pauses) == 3:
            raise asyncio.CancelledError

    async def nothing(_nats):
        return None

    monkeypatch.setattr(worker_review, "_review_cycle", cycle)
    monkeypatch.setattr(intake, "_consume_assignments", nothing)
    monkeypatch.setattr(intake, "_consume_delivery_results", nothing)
    monkeypatch.setattr(intake.asyncio, "sleep", pause)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(intake.process_backlog_tasks(_FakeNATS()))
    assert len(cycles) == 3
    assert pauses == [10, 30, 30]
    assert "boom at boot" in caplog.text


# --- a task queued twice runs once ----------------------------------------------


@pytest.mark.parametrize("together", [False, True])
def test_the_outbox_assignment_and_the_cycles_run_the_task_once(
    engine, monkeypatch, together
):
    """The outbox's message and the review cycle's re-dispatch carry different
    message ids, so the stream keeps both: the claim lets one of them run."""
    [item_id] = _tasks(engine, "todo")
    nats_client = _FakeNATS()
    asyncio.run(intake._dispatch_todo_items(nats_client))
    asyncio.run(intake._dispatch_todo_items(nats_client))
    # The cooldown marker: a second round queues nothing.
    [redispatched] = [p for s, p in nats_client.published if s == "task.assign"]
    from_outbox = {
        "backlog_item_id": item_id,
        "sprint_id": redispatched["sprint_id"],
    }
    ran = []

    async def run(_nats, ran_id, ctx):
        ran.append((ran_id, ctx["correlation_id"]))
        await asyncio.sleep(0.05)
        with Session(engine) as session:
            task_events.record(
                session,
                session.get(BacklogItem, ran_id),
                "delivered",
                "Developer",
                author="Dev",
                text=DELIVERABLE,
                status="in_review",
            )
            session.commit()

    async def present(_nats):
        return False

    monkeypatch.setattr(task_run, "_run_claimed_task", run)
    monkeypatch.setattr(intake.daemon_gate, "absent", present)
    monkeypatch.setattr(intake.preconditions, "hold_task", lambda *_a: False)

    def handle(payload, headers=None):
        msg = SimpleNamespace(data=json.dumps(payload).encode(), headers=headers)
        return intake._on_task_assign_held(nats_client, msg, payload)

    async def deliver():
        first = handle(from_outbox, {CORRELATION_HEADER: "c-1"})
        if together:
            await asyncio.gather(first, handle(redispatched))
        else:
            await first
            await handle(redispatched)

    asyncio.run(deliver())

    # The id came in the header alone, and the run has it.
    assert ran == [(item_id, "c-1")]
    with Session(engine) as session:
        claims = [
            e
            for e in task_events.for_task(session, item_id)
            if e.event_type == "claimed"
        ]
    assert len(claims) == 1
    assert _status(engine, item_id) == "in_review"
