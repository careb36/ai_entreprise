"""The engine: a task runs the workflow pinned when it started
(``docs/WORKFLOWS.md`` §3.5, §4 and §7.3, slice 3; issue #829;
``services/loop/workflow_engine.py``, ``worker/workflow_stage.py``,
``contracts/workflow_plan.py``).

Parity first: with nothing active the built-in runs, no row is written and
the review stage records exactly what it recorded before (a golden event
sequence); an active copy of the built-in records the same sequence. Then
what a stored version changes: the pin and its sha256 re-checked before
use, a version activated after a task started not applying to it, the
terminal guard refusing to close an unverified delivery, and a workflow
without review closing on evidence or asking a person. Every refusal blocks
the task for a person; none falls back to the built-in.
"""

from __future__ import annotations

import asyncio

import pytest
import task_events_helpers
from config import settings
from models import (
    AgentMessage,
    AuditLog,
    BacklogItem,
    Sprint,
    TaskEvent,
    TaskWorkflowRun,
)
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from services.contracts import workflow_plan, workflows
from services.loop import workflow_definitions, workflow_engine
from services.loop.worker import qa_review
from services.loop.worker import review as worker_review
from services.tasks import task_events, task_projection
from sqlmodel import select
from task_events_helpers import _company, _item, _sprint

db = task_events_helpers.db
OWNER = "owner@example.test"
DELIVERABLE = "```python path=src/a.py\nprint('a')\n```\n" + "word " * 60
PASS = [
    {"name": "files_written", "outcome": "pass", "observation": "src/a.py"},
    {"name": "tests_run", "outcome": "pass", "observation": "pytest passed"},
    {"name": "risk_tier", "outcome": "pass", "tier": "low", "reasons": []},
]
# Unverifiable, yet nothing the delivery gate sends back: QA sees it.
UNVERIFIABLE = [
    PASS[0],
    {"name": "tests_run", "outcome": "unverifiable", "observation": "no run"},
    PASS[2],
]


# A change the task does not ask for: QA would decide it; without QA a person does.
OUT_OF_SCOPE = {
    "name": "out_of_scope",
    "outcome": "pass",
    "blocks": [{"path": "src/b.py", "first_lines": ["x = 1"], "removed": 1}],
}


@pytest.fixture(autouse=True)
def delivery_tests_on(monkeypatch):
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", True)
    monkeypatch.setattr(qa_review, "AUTOPILOT_QA_REWORK_ENABLED", True)


# What differs between two runs of the same delivery on Glassroom.
_VARYING = ("task_id", "sprint_id", "event_id", "timestamp")


class _NATS(task_events_helpers._FakeNATS):
    def __init__(self):
        self.published = []

    async def publish(self, subject, payload, msg_id=None):
        self.published.append(payload)


def _definition(name="acme.default", review=True, **extra):
    graph = workflows.builtin_for(workflows.WORK, None, delivery_tests=True)
    graph["name"] = name
    if not review:
        graph["steps"] = [s for s in graph["steps"] if s["type"] != "review"]
        graph["steps"][-1]["after"] = ["verify"]
    return {**graph, **extra}


def _activate(db, company, definition):
    row = workflow_definitions.draft(db, company.id, definition, by=OWNER, user_id=None)
    return workflow_definitions.activate(db, row, by=OWNER, user_id=None)


def _claim(db, item):
    task_events.record(db, item, "claimed", "system", status="in_progress")
    db.commit()
    started = workflow_engine.start_task(db.get_bind(), item.id)
    db.expire_all()
    return started


def _deliver(db, company, item, checks=PASS):
    run = AgentRun(
        company_id=company.id,
        external_ref=f"task-{item.id}",
        producer=TASK_WORKER_PRODUCER,
        artifact_digest="0" * 64,
        artifact_size=1,
        claims={"files": ["src/a.py"]},
    )
    db.add(run)
    db.commit()
    unverifiable = any(c["outcome"] == "unverifiable" for c in checks)
    verdict = "unverifiable" if unverifiable else "verified"
    db.add(
        Verification(
            company_id=company.id, agent_run_id=run.id, verdict=verdict, checks=checks
        )
    )
    db.commit()
    db.refresh(item)
    task_events.record(
        db,
        item,
        "delivered",
        "Developer",
        author="Dev",
        text=DELIVERABLE,
        status="in_review",
    )
    db.commit()


def _review(db, monkeypatch, item, reply):
    calls = []

    def answer(agent, prompt, **kwargs):
        calls.append(prompt)
        return reply

    monkeypatch.setattr(qa_review, "_call_llm_for_review", answer)
    nats = _NATS()
    db.refresh(item)
    sprint = db.get(Sprint, item.sprint_id)
    histories = task_projection.histories_for(db, [item])
    asyncio.run(worker_review._review_task(db, nats, item, sprint, histories, set()))
    db.expire_all()
    return calls, nats.published


def _events_after_delivery(db, item):
    rows = db.exec(
        select(TaskEvent).where(TaskEvent.task_id == item.id).order_by(TaskEvent.id)
    ).all()
    kinds = [r.event_type for r in rows]
    tail = rows[kinds.index("delivered") + 1 :]
    return [(r.event_type, r.actor, r.task_status, r.payload) for r in tail]


def _scenario(db, monkeypatch, *, stored, reply, autonomy=2, checks=PASS):
    company = _company(db, autonomy)
    sprint = _sprint(db, company)
    if stored is not None:
        _activate(db, company, stored)
    item = _item(db, sprint, title="The parity task", status="todo")
    _item(db, sprint, status="todo")  # an open task: the sprint does not close here
    assert _claim(db, item)
    _deliver(db, company, item, checks)
    calls, published = _review(db, monkeypatch, item, reply)
    messages = db.exec(
        select(AgentMessage).where(AgentMessage.backlog_item_id == item.id)
    ).all()
    pins = db.exec(
        select(TaskWorkflowRun).where(TaskWorkflowRun.task_id == item.id)
    ).all()
    return {
        "item": db.get(BacklogItem, item.id),
        "calls": len(calls),
        "events": _events_after_delivery(db, item),
        "messages": [
            (m.from_name, m.from_role, m.to_role, m.kind, m.body) for m in messages
        ],
        "glassroom": [
            {k: v for k, v in p.items() if k not in _VARYING} for p in published
        ],
        "pins": pins,
    }


# --- the plan: what this engine runs ------------------------------------------


@pytest.mark.parametrize("kind", [None, workflows.ACCEPTANCE_TESTS_KIND])
@pytest.mark.parametrize("tests", [True, False])
def test_every_builtin_runs_in_the_stage_order(kind, tests):
    plan = workflow_plan.plan(
        workflows.builtin_for(workflows.WORK, kind, delivery_tests=tests)
    )
    assert plan["runs"] and plan["has_review"]
    assert plan["order"] == (["produce", "tests"] if tests else ["produce"]) + [
        "verify",
        "qa",
        "accept",
    ]


def test_a_workflow_without_review_runs_and_says_so():
    plan = workflow_plan.plan(_definition(review=False))
    assert plan["runs"] and not plan["has_review"]


@pytest.mark.parametrize(
    ("change", "reason", "slice_"),
    [
        (
            lambda g: g["steps"].append(
                {"key": "ping", "type": "notify", "after": ["accept"]}
            ),
            "engine_notify_after_close",
            None,
        ),
        (
            lambda g: (
                g["steps"].append({"key": "ping", "type": "notify", "after": ["qa"]}),
                g["steps"][-2].update(after=["ping"]),
            ),
            "engine_after_notify",
            None,
        ),
        (
            lambda g: g["steps"].append(
                {"key": "again", "type": "approve", "after": ["accept"]}
            ),
            "engine_step_count",
            None,
        ),
        (
            lambda g: g["steps"][0]["config"].update(producer="console"),
            "engine_config",
            9,
        ),
        (lambda g: g["steps"][1]["config"].update(criteria="run"), "engine_config", 5),
        # An approve step beside a review: only reviews run side by side.
        (lambda g: g["steps"][-1].update(after=["verify"]), "engine_order", None),
    ],
)
def test_what_this_engine_cannot_run_is_refused_by_name(change, reason, slice_):
    graph = _definition()
    change(graph)
    plan = workflow_plan.plan(graph)
    assert not plan["runs"]
    assert (reason, slice_) in [(r["reason"], r["slice"]) for r in plan["refusals"]]


# --- parity: nothing active is today's loop, byte for byte ----------------------


GOLDEN = {
    ("APPROVED: complete", 2): [("reviewed", "QA", "done")],
    ("APPROVED: complete", 1): [
        ("reviewed", "QA", "blocked"),
        ("risk_hold", "system", None),
    ],
    ("NEEDS WORK: add a test", 2): [
        ("reviewed", "QA", "todo"),
        ("sent_back", "system", None),
    ],
}


@pytest.mark.parametrize(("reply", "autonomy"), list(GOLDEN))
def test_with_nothing_active_the_review_stage_records_the_golden_sequence(
    db, monkeypatch, reply, autonomy
):
    builtin = _scenario(db, monkeypatch, stored=None, reply=reply, autonomy=autonomy)

    assert [e[:3] for e in builtin["events"]] == GOLDEN[(reply, autonomy)]
    assert builtin["calls"] == 1
    assert builtin["pins"] == []  # a built-in writes no row
    copy = _scenario(
        db, monkeypatch, stored=_definition(), reply=reply, autonomy=autonomy
    )
    # An active copy of the built-in records exactly the same, and pins it.
    for key in ("events", "messages", "glassroom", "calls"):
        assert copy[key] == builtin[key], key
    assert copy["item"].status == builtin["item"].status
    assert [(p.name, p.state) for p in copy["pins"]] == [("acme.default", "running")]


def test_a_builtin_claim_writes_nothing_new(db):
    company = _company(db)
    item = _item(db, _sprint(db, company), status="todo")
    task_events.record(db, item, "claimed", "system", status="in_progress")
    db.commit()
    before = db.exec(select(TaskEvent).where(TaskEvent.task_id == item.id)).all()

    assert workflow_engine.start_task(db.get_bind(), item.id) is True

    assert (
        db.exec(select(TaskEvent).where(TaskEvent.task_id == item.id)).all() == before
    )
    assert db.exec(select(TaskWorkflowRun)).all() == []


# --- the pin -----------------------------------------------------------------


def test_a_task_started_before_activation_keeps_the_builtin(db):
    company = _company(db)
    item = _item(db, _sprint(db, company), status="todo")
    task_events.record(db, item, "claimed", "system", status="in_progress")
    db.commit()
    row = _activate(db, company, _definition())
    row.activated_at = row.activated_at.replace(year=row.activated_at.year + 1)
    db.add(row)
    db.commit()

    assert workflow_engine.start_task(db.get_bind(), item.id) is True
    assert workflow_engine.current_pin(db, item.id) is None


def test_a_reattempt_keeps_its_pinned_version_until_the_task_settles(db):
    company = _company(db)
    first = _activate(db, company, _definition())
    item = _item(db, _sprint(db, company), status="todo")
    assert _claim(db, item)
    revised = workflow_definitions.draft(
        db, company.id, _definition(), by=OWNER, user_id=None, revises=first
    )
    workflow_definitions.activate(db, revised, by=OWNER, user_id=None)
    db.refresh(item)
    task_events.record(db, item, "sent_back", "system", text="Again.", status="todo")
    db.commit()

    assert _claim(db, item)
    assert workflow_engine.current_pin(db, item.id).version == first.version
    db.refresh(item)
    task_events.record(
        db, item, "approved_by_person", "person", text="Done.", status="done"
    )
    task_events.record(db, item, "moved", "person", text="Reopened.", status="todo")
    db.commit()
    assert _claim(db, item)
    assert workflow_engine.current_pin(db, item.id).version == revised.version


def test_an_altered_graph_blocks_the_task_for_a_person(db, monkeypatch):
    company = _company(db)
    row = _activate(db, company, _definition())
    item = _item(db, _sprint(db, company), status="todo")
    assert _claim(db, item)
    _deliver(db, company, item)
    pin = workflow_engine.current_pin(db, item.id)
    pin.graph = {**pin.graph, "steps": pin.graph["steps"][:-2]}  # QA removed by hand
    db.add(pin)
    db.commit()

    calls, _ = _review(db, monkeypatch, item, "APPROVED: fine")

    item = db.get(BacklogItem, item.id)
    assert calls == [] and item.status == "blocked"
    last = db.exec(
        select(TaskEvent)
        .where(TaskEvent.task_id == item.id)
        .order_by(TaskEvent.id.desc())
    ).first()
    assert last.payload["reason"] == "workflow digest_mismatch"
    assert last.payload["needs_person"] and last.payload["explicit_block"]
    assert task_projection.record_of(db, item, {}).next_step() is None
    assert db.get(TaskWorkflowRun, pin.id).state == "refused"
    audits = db.exec(
        select(AuditLog).where(AuditLog.action == "workflow_refused")
    ).all()
    assert [a.company_id for a in audits] == [company.id]
    assert row.status == "active"


def test_two_active_versions_for_one_kind_block_instead_of_choosing(db):
    company = _company(db)
    _activate(db, company, _definition("acme.one"))
    other = workflow_definitions.draft(
        db, company.id, _definition("acme.two"), by=OWNER, user_id=None
    )
    other.status = "active"  # two activations at once, past the 409
    db.add(other)
    db.commit()
    item = _item(db, _sprint(db, company), status="todo")

    assert _claim(db, item) is False

    assert db.get(BacklogItem, item.id).status == "blocked"
    assert db.exec(select(TaskWorkflowRun)).all() == []


# --- what a stored version decides ------------------------------------------


def test_the_guard_never_closes_an_unverified_delivery_a_reviewer_approved(
    db, monkeypatch
):
    builtin = _scenario(
        db, monkeypatch, stored=None, reply="APPROVED: ok", checks=UNVERIFIABLE
    )
    stored = _scenario(
        db, monkeypatch, stored=_definition(), reply="APPROVED: ok", checks=UNVERIFIABLE
    )

    assert builtin["item"].status == "done"  # today's rule, unchanged
    assert stored["item"].status == "blocked"
    assert [e[:3] for e in stored["events"]] == [
        ("reviewed", "QA", "blocked"),
        ("risk_hold", "system", None),
    ]
    assert (
        "terminal guard of workflow acme.default v1" in stored["events"][-1][3]["text"]
    )


def test_without_review_a_verified_delivery_closes_on_evidence(db, monkeypatch):
    run = _scenario(
        db, monkeypatch, stored=_definition(review=False), reply="APPROVED: unused"
    )

    assert run["calls"] == 0  # no reviewer is asked
    assert run["item"].status == "done"
    ((kind, actor, status, payload),) = run["events"]
    assert (kind, actor, status) == ("closed_on_evidence", "system", "done")
    assert payload["workflow"]["graph_sha256"] == run["pins"][0].graph_sha256
    assert run["pins"][0].state == "done"
    import history_check

    events = db.exec(
        select(TaskEvent)
        .where(TaskEvent.task_id == run["item"].id)
        .order_by(TaskEvent.id)
    ).all()
    task = {"id": run["item"].id, "status": "done", "comments": run["item"].comments}
    as_dicts = [
        {
            "id": e.id,
            "kind": e.event_type,
            "actor": e.actor,
            "task_status": e.task_status,
            "payload": e.payload,
        }
        for e in events
    ]
    pins = [{"graph": p.graph, "graph_sha256": p.graph_sha256} for p in run["pins"]]
    assert (
        history_check.check_task(
            task, [{"version": 1, "status": "verified"}], [], {}, as_dicts, pins
        )
        == []
    )


@pytest.mark.parametrize(
    ("autonomy", "checks"), [(1, PASS), (2, UNVERIFIABLE), (2, [*PASS, OUT_OF_SCOPE])]
)
def test_without_review_a_hold_or_an_unverified_delivery_waits_for_a_person(
    db, monkeypatch, autonomy, checks
):
    run = _scenario(
        db,
        monkeypatch,
        stored=_definition(review=False),
        reply="x",
        autonomy=autonomy,
        checks=checks,
    )

    assert run["calls"] == 0 and run["item"].status == "blocked"
    assert [e[:3] for e in run["events"]] == [("risk_hold", "system", "blocked")]
    assert task_projection.record_of(db, run["item"], {}).awaits_risk_acceptance()


# --- slice 5: reviews in sequence and the approve step ----------------------


def _two_reviews(**approve):
    graph = _definition("acme.two")
    graph["steps"][-1]["after"] = ["arch"]
    graph["steps"].insert(
        -1,
        {
            "key": "arch",
            "type": "review",
            "after": ["qa"],
            "config": {"role": "Architect"},
        },
    )
    graph["steps"][-1]["config"].update(approve)
    return graph


def test_a_second_review_reads_the_delivery_after_the_first_approves(db, monkeypatch):
    run = _scenario(db, monkeypatch, stored=_two_reviews(), reply="APPROVED: QA ok")

    item = run["item"]
    assert item.status == "in_review"  # the next review follows; nothing closed
    ((kind, actor, status, payload),) = run["events"]
    assert (kind, actor, status) == ("reviewed", "QA", None)
    assert payload["workflow_step"] == "qa" and payload["verdict"] == "approved"
    roles = []
    monkeypatch.setattr(
        worker_review, "_reviewer_of", _spy(worker_review._reviewer_of, roles)
    )
    _review(db, monkeypatch, item, "APPROVED: the design holds")
    assert roles[-1] == "Architect"
    assert db.get(BacklogItem, item.id).status == "done"
    _review(db, monkeypatch, item, "APPROVED: again")  # done: not in review now


def test_a_second_reviewer_sends_the_work_back_and_every_review_reads_it_again(
    db, monkeypatch
):
    run = _scenario(db, monkeypatch, stored=_two_reviews(), reply="APPROVED: QA ok")
    item = run["item"]
    _review(db, monkeypatch, item, "NEEDS WORK: split the module")
    assert db.get(BacklogItem, item.id).status == "todo"
    item = db.get(BacklogItem, item.id)
    task_events.record(
        db, item, "delivered", "Dev", author="Dev", text=DELIVERABLE, status="in_review"
    )
    db.commit()
    roles = []
    monkeypatch.setattr(
        worker_review, "_reviewer_of", _spy(worker_review._reviewer_of, roles)
    )
    _review(db, monkeypatch, item, "APPROVED: QA again")
    assert roles[-1] == "QA"
    assert db.get(BacklogItem, item.id).status == "in_review"


def test_two_reviews_that_come_to_one_role_wait_for_a_person(db, monkeypatch):
    company = _company(db)
    sprint = _sprint(db, company)
    _activate(db, company, _two_reviews())
    item = _item(db, sprint, status="todo", assignee="Architect")
    _item(db, sprint, status="todo")
    assert _claim(db, item)
    _deliver(db, company, item)

    calls, _ = _review(db, monkeypatch, item, "APPROVED: unused")

    assert calls == [] and db.get(BacklogItem, item.id).status == "blocked"
    last = db.exec(
        select(TaskEvent)
        .where(TaskEvent.task_id == item.id)
        .order_by(TaskEvent.id.desc())
    ).first()
    assert last.payload["reason"] == "workflow review_role"


def test_an_approve_step_asking_every_time_holds_an_approval(db, monkeypatch):
    graph = _definition()
    graph["steps"][-1]["config"] = {"when": "always", "approver": "person_only"}
    run = _scenario(db, monkeypatch, stored=graph, reply="APPROVED: fine")

    assert run["item"].status == "blocked"
    assert [e[:3] for e in run["events"]] == [
        ("reviewed", "QA", "blocked"),
        ("risk_hold", "system", None),
    ]
    assert "approve step of workflow acme.default v1" in run["events"][-1][3]["text"]
    from services.loop import sprint_control

    assert sprint_control.workflow_approvers(db, run["item"].id) == "person_only"


def _spy(real, seen):
    def spy(session, sprint, item=None, role=None):
        seen.append(role)
        return real(session, sprint, item, role)

    return spy
