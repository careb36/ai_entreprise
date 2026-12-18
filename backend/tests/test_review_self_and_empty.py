"""
Two holes a sprint showed (#736's follow-up, task 17): a task QA wrote was
reviewed by QA, and an approval of a delivery that wrote no file closed the
task with nothing the Verifier could check.

- The reviewer of a task assigned to QA is the company's Architect; a
  company with no Architect keeps QA (``review._reviewer_role``).
- An approved delivery that wrote no file waits for a person
  (``review_hold.person_hold``); one that declared a file closes as before.
- Reviews side by side (``docs/WORKFLOWS.md`` slice 7, ``review_branches``):
  each branch's verdict is recorded with its step, the platform joins them,
  a branch's ``NEEDS WORK:`` sends the work back, and no role reviews its own
  work.
"""

import threading
import time
from uuid import uuid4

import history_check_workflows
import pytest
import task_events_helpers
import worker_stages
from models import Agent, BacklogItem, Company, Sprint, TaskEvent, TaskWorkflowRun
from services.learning import scrum_master
from services.loop.worker import qa_review, review_branches, review_hold
from services.loop.worker import review as worker_review
from services.tasks import task_events
from sqlalchemy import text
from sqlmodel import select
from test_review_gate import WITH_FILE as DELIVERABLE
from test_review_gate import _run_cycle, _state, db  # noqa: F401
from test_workflow_engine import DELIVERABLE as DELIVERED
from test_workflow_engine import _activate, _claim, _definition, _deliver

NO_FILE = "I could not write the script: the e2e harness is not in my context. " * 4


def _sprint(session, *roles: str) -> Sprint:
    company = Company(company_name=f"Review {uuid4().hex[:8]}", autonomy_level=2)
    session.add(company)
    session.commit()
    session.refresh(company)
    for role in roles:
        session.add(Agent(company_id=company.id, name=f"{role} one", role=role))
    sprint = Sprint(company_id=company.id, sprint_name="S", scope_size="S")
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    return sprint


def _item(session, sprint: Sprint, assignee: str, text: str) -> BacklogItem:
    item = BacklogItem(
        sprint_id=sprint.id,
        title=f"Task {uuid4().hex[:8]}",
        status="in_review",
        assignee=assignee,
        comments=[{"author": assignee, "text": text, "created_at": ""}],
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def test_a_task_qa_wrote_is_reviewed_by_the_architect(db):  # noqa: F811
    sprint = _sprint(db, "QA", "Architect")
    item = _item(db, sprint, "QA", DELIVERABLE)

    reviewer = worker_review._reviewer_of(db, sprint, item)

    assert (reviewer["role"], reviewer["name"]) == ("Architect", "Architect one")


def test_any_other_task_is_reviewed_by_qa(db):  # noqa: F811
    sprint = _sprint(db, "QA", "Architect")
    item = _item(db, sprint, "Developer", DELIVERABLE)

    assert worker_review._reviewer_of(db, sprint, item)["role"] == "QA"


def test_without_an_architect_qa_still_reviews(db):  # noqa: F811
    sprint = _sprint(db, "QA")
    item = _item(db, sprint, "QA", DELIVERABLE)

    assert worker_review._reviewer_of(db, sprint, item)["role"] == "QA"


def test_an_approved_delivery_that_wrote_no_file_waits_for_a_person(db, monkeypatch):  # noqa: F811
    sprint = _sprint(db, "QA")
    item = _item(db, sprint, "Developer", NO_FILE)

    calls = _run_cycle(monkeypatch, "APPROVED: honest escalation", db, item.id)

    status, comments = _state(db, item.id)
    assert len(calls) == 1
    assert status == "blocked"
    assert any(review_hold.NO_FILES_REASON in text for _author, text in comments)


def test_an_approved_delivery_with_a_file_closes(db, monkeypatch):  # noqa: F811
    sprint = _sprint(db, "QA")
    item = _item(db, sprint, "Developer", DELIVERABLE)

    _run_cycle(monkeypatch, "APPROVED: complete", db, item.id)

    assert _state(db, item.id)[0] == "done"


# --- reviews side by side (docs/WORKFLOWS.md slice 7) --------------------------


@pytest.fixture()
def wdb(monkeypatch, sqlite_session):
    """``task_events_helpers.db``: a stubbed triage, and no open sprint left."""
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    monkeypatch.setattr(scrum_master, "ask_triage", lambda *a, **k: "")
    monkeypatch.setattr(qa_review, "AUTOPILOT_QA_REWORK_ENABLED", True)
    yield sqlite_session
    sqlite_session.rollback()
    sqlite_session.exec(
        text(
            "UPDATE sprints SET status = 'cancelled' WHERE company_id IN "
            "(SELECT id FROM companies WHERE company_name LIKE 'Ev %')"
        )
    )
    sqlite_session.commit()


def _side_by_side(notify=False, **limits):
    graph = _definition("acme.side")
    arch = {"key": "arch", "type": "review", "after": ["verify"]}
    graph["steps"].insert(-1, {**arch, "config": {"role": "Architect"}})
    graph["steps"][-1]["after"] = ["qa", "arch"]
    if notify:
        graph["steps"].append(
            {"key": "tell", "type": "notify", "after": ["qa", "arch"]}
        )
    return {**graph, **({"limits": limits} if limits else {})}


def _task(session, graph, assignee="Developer"):
    company = task_events_helpers._company(session)
    sprint = task_events_helpers._sprint(session, company)
    _activate(session, company, graph)
    item = task_events_helpers._item(session, sprint, status="todo", assignee=assignee)
    task_events_helpers._item(session, sprint, status="todo")  # the sprint stays open
    assert _claim(session, item)
    _deliver(session, company, item)
    return company, item


def _round(session, monkeypatch, item, replies, seen=None):
    calls, lock, live = [], threading.Lock(), [0]

    def answer(agent, prompt, **kwargs):
        with lock:
            calls.append(agent["role"])
            live[0] += 1
            (seen if seen is not None else []).append(live[0])
        time.sleep(0.05)
        with lock:
            live[0] -= 1
        return replies[agent["role"]]

    monkeypatch.setattr(qa_review, "_call_llm_for_review", answer)
    session.refresh(item)
    sprint = session.get(Sprint, item.sprint_id)
    histories = task_events_helpers.task_projection.histories_for(session, [item])
    nats = task_events_helpers._FakeNATS()
    worker_review.asyncio.run(
        worker_review._review_task(session, nats, item, sprint, histories, set())
    )
    session.expire_all()
    return sorted(calls)


def _events(session, item):
    rows = session.exec(
        select(TaskEvent).where(TaskEvent.task_id == item.id).order_by(TaskEvent.id)
    ).all()
    return [
        {"id": r.id, "kind": r.event_type, "actor": r.actor}
        | {"task_status": r.task_status, "payload": r.payload or {}}
        for r in rows
    ]


def _after_delivery(events):
    last = max(i for i, e in enumerate(events) if e["kind"] == "delivered")
    return [(e["kind"], e["actor"], e["task_status"]) for e in events[last + 1 :]]


def test_reviews_side_by_side_run_together_and_close_on_every_approval(
    wdb, monkeypatch
):
    _, item = _task(wdb, _side_by_side(notify=True))
    seen = []
    ok = {"QA": "APPROVED: tests pass", "Architect": "APPROVED: design holds"}

    assert _round(wdb, monkeypatch, item, ok, seen) == ["Architect", "QA"]

    assert max(seen) == 2  # both sessions ran at once
    events = _events(wdb, item)
    assert _after_delivery(events) == [
        ("reviewed", "QA", None),
        ("reviewed", "Architect", "done"),
        ("notified", "system", None),
    ]
    branch, join = events[-3]["payload"], events[-2]["payload"]
    assert branch["workflow_step"] == "qa" and branch["verdict"] == "approved"
    assert "workflow_step" not in join  # the join's verdict closes the task
    assert join["workflow_join"]["verdicts"] == {"qa": "approved", "arch": "approved"}
    pin = wdb.exec(select(TaskWorkflowRun).where(TaskWorkflowRun.task_id == item.id))
    pins = [{"graph": p.graph, "start_event_id": p.start_event_id} for p in pin]
    assert history_check_workflows._every_review(events, pins) == []


def test_the_bound_on_parallel_sessions_holds(wdb, monkeypatch):
    monkeypatch.setattr(review_branches, "PARALLEL_REVIEWS", 1)
    _, item = _task(wdb, _side_by_side())
    seen = []
    ok = {"QA": "APPROVED: fine", "Architect": "APPROVED: fine"}
    _round(wdb, monkeypatch, item, ok, seen)
    assert max(seen) == 1 and wdb.get(BacklogItem, item.id).status == "done"


def test_any_branch_that_needs_work_sends_the_delivery_back(wdb, monkeypatch):
    _, item = _task(wdb, _side_by_side())
    replies = {"QA": "APPROVED: fine", "Architect": "NEEDS WORK: split the module"}

    _round(wdb, monkeypatch, item, replies)

    assert wdb.get(BacklogItem, item.id).status == "todo"
    # The send-back is decided first; the other branch's verdict follows it.
    assert _after_delivery(_events(wdb, item)) == [
        ("reviewed", "Architect", "todo"),
        ("sent_back", "system", None),
        ("reviewed", "QA", None),
    ]


def test_a_branch_that_fails_leaves_the_join_open_and_runs_alone_again(
    wdb, monkeypatch
):
    _, item = _task(wdb, _side_by_side())
    replies = {"QA": "APPROVED: fine", "Architect": "I think it is fine"}

    _round(wdb, monkeypatch, item, replies)

    assert wdb.get(BacklogItem, item.id).status == "in_review"
    assert _after_delivery(_events(wdb, item)) == [
        ("review_failed", "system", None),
        ("reviewed", "QA", None),
    ]
    replies["Architect"] = "APPROVED: on reflection"
    assert _round(wdb, monkeypatch, item, replies) == ["Architect"]
    assert wdb.get(BacklogItem, item.id).status == "done"


@pytest.mark.parametrize("counting", ["shared", "per_source"])
def test_a_spent_budget_blocks_whichever_branch_asks(wdb, monkeypatch, counting):
    _, item = _task(wdb, _side_by_side(rework=1, rework_counting=counting))
    both = {"QA": "NEEDS WORK: a test", "Architect": "NEEDS WORK: a module"}
    if counting == "per_source":  # the Architect's own budget is spent first
        _round(wdb, monkeypatch, item, {**both, "QA": "APPROVED: fine"})
        assert wdb.get(BacklogItem, item.id).status == "todo"
        item = wdb.get(BacklogItem, item.id)
        task_events.record(
            wdb,
            item,
            "delivered",
            "Dev",
            author="Dev",
            text=DELIVERED,
            status="in_review",
        )
        wdb.commit()
    # Shared: two requests in one round spend two of a budget of one.
    _round(wdb, monkeypatch, item, both)
    assert wdb.get(BacklogItem, item.id).status == "blocked"
    tail = _after_delivery(_events(wdb, item))
    assert {a for k, a, _ in tail if k == "reviewed"} == {"QA", "Architect"}
    assert ("blocked", "system", None) in tail


def test_a_reviewer_side_by_side_never_reviews_its_own_work(wdb, monkeypatch):
    _, item = _task(wdb, _side_by_side(), assignee="Architect")
    ok = {"QA": "APPROVED: fine", "Architect": "APPROVED: mine"}
    assert _round(wdb, monkeypatch, item, ok) == []
    assert wdb.get(BacklogItem, item.id).status == "blocked"
