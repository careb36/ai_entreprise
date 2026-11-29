"""A refuted delivery goes back at handoff, never waiting in review.

Sprint 6, task 22 (2026-11-28): the evidence refuted delivery #41, but the
task sat in ``in_review`` because the review cycle, where the delivery gate
ran, skips a paused sprint. ``review.gate_delivered`` runs the gate when the
worker hands the task over (``task_run._hand_to_qa``).
"""

import asyncio
from uuid import uuid4

from models import BacklogItem, Company, Sprint
from services.loop.worker import record, review
from services.tasks import task_events, task_projection


class _Nats:
    jetstream_enabled = False

    def __init__(self):
        self.published = []

    async def publish(self, subject, payload, msg_id=None):
        self.published.append((subject, payload))


def _delivered(session, monkeypatch, status="paused"):
    monkeypatch.setattr(review, "engine", session.get_bind())
    company = Company(company_name=f"Gate {uuid4().hex[:6]}")
    session.add(company)
    session.commit()
    sprint = Sprint(
        company_id=company.id, sprint_name="S", scope_size="S", status=status
    )
    session.add(sprint)
    session.commit()
    item = BacklogItem(sprint_id=sprint.id, title="T", status="todo", assignee="Dev")
    session.add(item)
    session.commit()
    task_events.record(
        session, item, "delivered", "Dev", status="in_review", text="the work"
    )
    session.commit()
    return sprint, item


def test_a_refuted_delivery_goes_back_even_while_the_sprint_is_paused(
    sqlite_session, monkeypatch
):
    _sprint, item = _delivered(sqlite_session, monkeypatch)
    monkeypatch.setattr(
        record, "_delivery_gate", lambda *a: ("tests failed", "2 tests failed")
    )
    assert asyncio.run(review.gate_delivered(_Nats(), item.id)) is True
    sqlite_session.refresh(item)
    assert item.status == "todo"
    events = task_projection.histories_for(sqlite_session, [item])[item.id]
    assert "NEEDS WORK: tests failed" in str(events[-1])


def test_a_delivery_the_evidence_did_not_refute_stays_for_review(
    sqlite_session, monkeypatch
):
    _sprint, item = _delivered(sqlite_session, monkeypatch, status="active")
    for gate in (None, ("delivery queued", "the daemon is away")):
        monkeypatch.setattr(record, "_delivery_gate", lambda *a, g=gate: g)
        assert asyncio.run(review.gate_delivered(_Nats(), item.id)) is False
        sqlite_session.refresh(item)
        assert item.status == "in_review"
