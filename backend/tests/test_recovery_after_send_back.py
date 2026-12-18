"""A person's send-back is not undone by the blocked-task recovery (issue #766).

After phase 0 the owner sent tasks 17 and 18 back to work; ten seconds later
the review cycle "recovered" them to review and the gate judged their old
delivery again, spending a rework of the new attempt's budget. The cycle's
session still held them as ``blocked``, and ``next_step`` read the delivery
from before the send-back as one to review.

The last section is the other recovery that must stop (issue #901): a task
returned to todo ``TASK_RECOVERY_LIMIT`` times with no progress between is
blocked for a person, not redispatched forever.
"""

from __future__ import annotations

import asyncio

import test_replicas
from models import BacklogItem
from services.loop import replicas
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
