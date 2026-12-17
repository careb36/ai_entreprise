"""A task's workflow, read-only: ``GET /v1/tasks/{id}/workflow``
(``docs/WORKFLOWS.md``, slice 1; issue #829).

With nothing configured a task resolves to the built-in for its kind, which
equals today's loop: the budgets are the loop's own, each step's state is
read from the task's latest attempt with the events, run and Verification it
rests on, and the terminal guard's reasons come from the review stage's own
hold check. Reading it writes nothing. ``services/loop/workflow_view.py``.
"""

from __future__ import annotations

import pytest
import task_events_helpers
from config import settings
from models import Agent, BacklogItem, BoardColumn, TaskEvent
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from services.contracts import workflows
from services.loop import (
    delivery_checks,
    sprint_control,
    workflow_bindings,
    workflow_definitions,
    workflow_engine,
    workflow_view,
)
from services.loop.worker import qa_review, review
from services.tasks import task_events
from services.tasks.board import DELIVERY_GATE_AUTHOR, RISK_HOLD_PREFIX
from sqlmodel import select
from task_events_helpers import _company, _headers, _item, _sprint

db = task_events_helpers.db
signing_key = task_events_helpers.signing_key

DELIVERABLE = "```python path=src/a.py\nprint('a')\n```\n" + "word " * 60


@pytest.fixture(autouse=True)
def delivery_tests_on(monkeypatch):
    """The deployment's default (the suite turns it off, ``_preconditions``)."""
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", True)


def _run(db, company_id, item, verdict="verified", checks=None):
    run = AgentRun(
        company_id=company_id,
        external_ref=f"task-{item.id}",
        version=1
        + len(
            db.exec(
                select(AgentRun).where(
                    AgentRun.external_ref == f"task-{item.id}",
                    AgentRun.company_id == company_id,
                )
            ).all()
        ),
        producer=TASK_WORKER_PRODUCER,
        artifact_digest="0" * 64,
        artifact_size=1,
        claims={"files": ["src/a.py"]},
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    verification = Verification(
        company_id=company_id,
        agent_run_id=run.id,
        verdict=verdict,
        checks=checks
        if checks is not None
        else [
            {"name": "tests_run", "outcome": "pass", "observation": "pytest passed"},
            {"name": "risk_tier", "tier": "low", "reasons": []},
        ],
    )
    db.add(verification)
    db.commit()
    db.refresh(verification)
    return run, verification


def _deliver(db, company_id, item, verdict="verified", checks=None):
    """Claimed, verified and delivered: one attempt up to QA's hand-off."""
    run, verification = _run(db, company_id, item, verdict, checks)
    task_events.record(db, item, "claimed", "system", status="in_progress")
    task_events.record(
        db,
        item,
        "verified",
        "system",
        text="Delivered and verified.",
        status="in_progress",
        run_id=run.id,
        verification_id=verification.id,
    )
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
    return run, verification


def _get(test_client, db, item, company):
    viewer = _headers(db, company.id, "Viewer")
    response = test_client.get(f"/v1/tasks/{item.id}/workflow", headers=viewer)
    assert response.status_code == 200, response.text
    return response.json()


def _steps(body):
    return {s["key"]: s for s in body["steps"]}


def test_the_route_is_company_scoped(test_client, db, signing_key):
    company, other = _company(db), _company(db)
    item = _item(db, _sprint(db, company))
    outsider = _headers(db, other.id, "Viewer")
    assert (
        test_client.get(f"/v1/tasks/{item.id}/workflow", headers=outsider).status_code
        == 403
    )
    assert test_client.get(f"/v1/tasks/{item.id}/workflow").status_code == 401
    viewer = _headers(db, company.id, "Viewer")
    assert (
        test_client.get("/v1/tasks/987654/workflow", headers=viewer).status_code == 404
    )


def test_an_unclaimed_task_resolves_to_the_built_in_default(
    test_client, db, signing_key
):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    body = _get(test_client, db, item, company)

    assert body["source"] == "builtin" and body["resolved_from"] == "builtin_default"
    assert body["binding"] == {
        "point": "todo",
        "column": None,
        "kind": None,
        "id": None,
    }
    assert body["definition"] == workflows.builtin_for(
        workflows.WORK, delivery_tests=settings.DELIVERY_TESTS_ENABLED
    )
    assert body["definition_sha256"] == workflows.definition_sha256(body["definition"])
    assert body["validation"] == {"valid": True, "refusals": [], "notes": []}
    assert body["pinned"] is None  # no run pins a version before the engine (slice 3)
    assert body["attempt"] == {"number": 0, "open": False}
    assert {s["state"] for s in body["steps"]} == {workflow_view.PENDING}
    assert body["guard"] == {"state": "waiting", "reasons": ["steps_pending"]}
    assert [s["ready_set"] for s in body["steps"]] == list(range(len(body["steps"])))
    locked = [s["key"] for s in body["steps"] if s["locked"]]
    assert locked == ["verify"]


def test_the_budgets_are_the_ones_the_loop_applies(test_client, db, signing_key):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    limits = _get(test_client, db, item, company)["limits"]
    assert limits["rework"] == qa_review.rework_limit(db, company.id)
    assert limits["rework_source"] == "deployment"
    assert limits["rework_counting"] == "shared"  # one budget per task (#766)
    assert limits["review_failures"] == review.MAX_QA_REVIEW_FAILURES
    assert limits["ceiling"] == workflows.BUDGET_CEILING

    db.refresh(company)
    company.limits = {"max_reworks": 1}
    db.add(company)
    db.commit()
    limits = _get(test_client, db, item, company)["limits"]
    assert limits == {**limits, "rework": 1, "rework_source": "company"}


def test_without_delivery_tests_the_task_has_no_test_step(
    test_client, db, signing_key, monkeypatch
):
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", False)
    company = _company(db)
    item = _item(db, _sprint(db, company))
    body = _get(test_client, db, item, company)
    assert body["delivery_tests"] is False
    assert [s["type"] for s in body["steps"]] == [
        "produce",
        "verify",
        "review",
        "approve",
    ]


def test_qa_test_writing_task_resolves_to_its_variant_reviewed_by_the_architect(
    test_client, db, signing_key
):
    company = _company(db)
    db.add(Agent(company_id=company.id, name="Ada", role="Architect"))
    db.commit()
    item = _item(db, _sprint(db, company), kind="acceptance_tests", assignee="QA")
    body = _get(test_client, db, item, company)
    assert body["resolved_from"] == "builtin_kind"
    assert body["definition"]["name"] == workflows.ACCEPTANCE_TESTS_NAME
    # No role reviews its own work, as the review stage decides today.
    assert _steps(body)["qa"]["reviewer"] == "Architect"
    # The same kind the loop guards QA's test files for (the evidence's name).
    assert workflows.ACCEPTANCE_TESTS_KIND == delivery_checks.ACCEPTANCE_KIND


def test_an_approved_task_shows_every_step_done_and_its_records(
    test_client, db, signing_key
):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    run, verification = _deliver(db, company.id, item)
    task_events.record(
        db,
        item,
        "reviewed",
        "QA",
        author="Quinn",
        text="APPROVED: fine",
        status="done",
        payload={"verdict": "approved"},
    )
    db.commit()
    body = _get(test_client, db, item, company)
    steps = _steps(body)

    assert steps["produce"]["state"] == "done"
    assert steps["produce"]["run_ids"] == [run.id]
    assert steps["tests"]["state"] == "done"
    assert steps["tests"]["tests"] == {
        "outcome": "pass",
        "observation": "pytest passed",
    }
    assert (
        steps["verify"]["state"] == "done" and steps["verify"]["verdict"] == "verified"
    )
    assert steps["verify"]["verification_ids"] == [verification.id]
    assert steps["qa"]["state"] == "done" and steps["qa"]["verdict"] == "approved"
    assert steps["qa"]["reviewer"] == "QA"
    assert steps["accept"]["state"] == "not_needed"
    assert body["guard"]["state"] == "closed"
    assert body["guard"]["closed_by"]["actor"] == "QA"
    assert body["attempt"] == {"number": 1, "open": False}
    # The claims and observations each step produces, as the registry fixes them.
    natures = {p["item"]: p["nature"] for p in steps["produce"]["produces"]}
    assert natures["files"] == "claim" and natures["tool_calls"] == "observation"


def test_a_delivery_the_gate_sent_back_is_the_verify_steps_decision(
    test_client, db, signing_key
):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    refuted = [{"name": "tests_run", "outcome": "refuted", "observation": "1 failed"}]
    _deliver(db, company.id, item, verdict="refuted", checks=refuted)
    task_events.record(
        db,
        item,
        "reviewed",
        "gate",
        author=DELIVERY_GATE_AUTHOR,
        text="NEEDS WORK: tests failed — 1 failed. Fix the code.",
        status="todo",
    )
    db.commit()
    body = _get(test_client, db, item, company)
    steps = _steps(body)
    assert steps["produce"]["state"] == "done"
    assert steps["tests"]["tests"]["outcome"] == "refuted"
    assert steps["verify"]["state"] == "sent_back"
    assert steps["verify"]["verdict"] == "refuted"
    assert steps["verify"]["detail"].startswith("NEEDS WORK: tests failed")
    assert steps["qa"]["state"] == "pending"
    assert body["used"]["reworks"] == 1
    assert body["attempt"]["open"] is False
    # Back in To do: the guard waits for the next attempt's steps.
    assert body["guard"]["state"] == "waiting"


def test_in_review_the_guard_names_who_must_accept_from_the_hold_check(
    test_client, db, signing_key
):
    company = _company(db, autonomy=1)
    item = _item(db, _sprint(db, company))
    _deliver(db, company.id, item)
    body = _get(test_client, db, item, company)
    assert _steps(body)["qa"]["state"] == "running"
    guard = body["guard"]
    assert guard["state"] == "waiting" and guard["reasons"] == [
        workflows.REVIEW_PENDING
    ]
    assert guard["verdict"] == "verified"
    # What QA's approval would lead to, from the review stage's own hold check.
    assert guard["hold_source"] == "hold_check"
    assert guard["hold_reasons"] == [sprint_control.HUMAN_LED_REASON]


def test_a_refuted_run_in_review_is_refused_by_the_guard(test_client, db, signing_key):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    _deliver(db, company.id, item, verdict="unverifiable", checks=[])
    guard = _get(test_client, db, item, company)["guard"]
    assert guard["state"] == "refused" and guard["reasons"] == [workflows.NOT_VERIFIED]
    assert guard["hold_source"] == "not_read"


def test_a_high_risk_hold_waits_on_the_approve_step(test_client, db, signing_key):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    _deliver(db, company.id, item)
    task_events.record(
        db,
        item,
        "reviewed",
        "QA",
        author="Quinn",
        text="APPROVED: fine",
        status="blocked",
        payload={"verdict": "approved"},
    )
    note = f"{RISK_HOLD_PREFIX} (auth: src/auth.py). Mark it done to accept it."
    task_events.record(db, item, "risk_hold", "system", text=note)
    db.commit()
    body = _get(test_client, db, item, company)
    assert _steps(body)["accept"]["state"] == "waiting"
    assert body["guard"]["state"] == "needs_person"
    assert body["guard"]["hold_reasons"] == [note]
    assert body["guard"]["hold_source"] == "recorded"

    task_events.record(
        db,
        item,
        "approved_by_person",
        "person",
        text="Accepted.",
        status="done",
    )
    db.commit()
    body = _get(test_client, db, item, company)
    assert _steps(body)["accept"]["state"] == "done"
    assert _steps(body)["accept"]["by"] == "person"
    assert body["guard"]["state"] == "closed"


def test_a_rework_starts_a_new_attempt_at_produce(test_client, db, signing_key):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    _deliver(db, company.id, item)
    task_events.record(
        db,
        item,
        "reviewed",
        "QA",
        author="Quinn",
        text="NEEDS WORK: add a test",
        status="todo",
        payload={"verdict": "needs_work"},
    )
    db.commit()
    steps = _steps(_get(test_client, db, item, company))
    assert steps["qa"]["state"] == "sent_back"
    task_events.record(db, item, "claimed", "system", status="in_progress")
    db.commit()
    body = _get(test_client, db, item, company)
    steps = _steps(body)
    assert body["attempt"] == {"number": 2, "open": True}
    assert steps["produce"]["state"] == "running"
    assert [steps[k]["state"] for k in ("tests", "verify", "qa", "accept")] == [
        "pending"
    ] * 4
    assert body["used"]["reworks"] == 1


def test_reading_the_workflow_writes_nothing(test_client, db, signing_key):
    company = _company(db, autonomy=1)
    item = _item(db, _sprint(db, company))
    _deliver(db, company.id, item)

    def counts():
        db.expire_all()
        events = db.exec(select(TaskEvent).where(TaskEvent.task_id == item.id)).all()
        return len(events), db.get(type(item), item.id).status, len(item.comments or [])

    before = counts()
    _get(test_client, db, item, company)
    _get(test_client, db, item, company)
    assert counts() == before


def test_another_companys_verification_is_never_read(test_client, db, signing_key):
    company, other = _company(db), _company(db)
    item = _item(db, _sprint(db, company))
    _, foreign = _run(db, other.id, item, verdict="verified")
    task_events.record(db, item, "claimed", "system", status="in_progress")
    task_events.record(
        db,
        item,
        "verified",
        "system",
        text="Verified.",
        status="in_progress",
        verification_id=foreign.id,
    )
    db.commit()
    steps = _steps(_get(test_client, db, item, company))
    assert steps["tests"]["tests"] is None


@pytest.mark.parametrize("kind", [None, "acceptance_tests", "documentation"])
def test_the_projection_covers_every_step_of_the_built_in(kind):
    definition = workflows.builtin_for(workflows.WORK, kind)
    steps = workflow_view.project_steps(definition, [], {}, "todo", "QA")
    assert [s["key"] for s in steps] == [s["key"] for s in definition["steps"]]
    assert workflow_view.NOT_PROJECTED not in {s["state"] for s in steps}


def test_each_of_two_reviews_shows_its_own_reviewers_verdict():
    graph = workflows.builtin_for(workflows.WORK, None)
    graph["steps"].insert(-1, {"key": "arch", "type": "review", "after": ["qa"]})
    ok = {"kind": "reviewed", "actor": "QA", "payload": {"verdict": "approved"}}
    events = [{"kind": "claimed", "actor": "system"}, ok]
    roles = {"qa": "QA", "arch": "Architect"}
    steps = {
        s["key"]: s
        for s in workflow_view.project_steps(
            graph, events, {}, "in_review", "QA", roles
        )
    }
    assert (steps["qa"]["state"], steps["arch"]["state"]) == ("done", "running")


def test_a_stored_version_shows_as_what_will_run_then_as_the_pin(
    test_client, db, signing_key
):
    """Slice 3: an active version replaces the built-in for tasks started
    after it; the panel reads the pin the worker reads, checked the same way."""
    from services.loop import workflow_definitions, workflow_engine

    company = _company(db)
    graph = {**workflows.builtin_for(workflows.WORK), "name": "acme.default"}
    row = workflow_definitions.draft(
        db, company.id, graph, by="o@example.test", user_id=None
    )
    workflow_definitions.activate(db, row, by="o@example.test", user_id=None)
    item = _item(db, _sprint(db, company))

    body = _get(test_client, db, item, company)
    assert (body["source"], body["resolved_from"], body["pinned"]) == (
        "stored",
        "active",
        None,
    )
    task_events.record(db, item, "claimed", "system", status="in_progress")
    db.commit()
    assert workflow_engine.start_task(db.get_bind(), item.id)
    db.expire_all()
    body = _get(test_client, db, item, company)
    assert body["resolved_from"] == "pinned"
    assert body["definition_sha256"] == row.graph_sha256
    assert body["pinned"]["check"] == {"runs": True}
    assert body["pinned"]["name"] == "acme.default"


# --- bindings and budgets (slice 5) -------------------------------------------
BY = "o@example.test"


def _bound(db, company, name, *, column=None, kind=None, limits=None, bind=True):
    graph = {**workflows.builtin_for(workflows.WORK), "name": name}
    if limits:
        graph["limits"] = limits
    row = workflow_definitions.draft(db, company.id, graph, by=BY, user_id=None)
    row = workflow_definitions.activate(db, row, by=BY, user_id=None)
    if bind:
        workflow_bindings.bind(
            db,
            company.id,
            workflow_name=name,
            column_id=column,
            kind=kind,
            by=BY,
            user_id=None,
        )
    return row


def _claimed(db, item):
    task_events.record(db, item, "claimed", "system", status="in_progress")
    db.commit()
    assert workflow_engine.start_task(db.get_bind(), item.id)
    db.expire_all()
    return workflow_engine.current_pin(db, item.id)


def test_a_card_claimed_from_a_bound_column_runs_its_workflow(
    test_client, db, signing_key
):
    company = _company(db)
    sprint = _sprint(db, company)
    column = BoardColumn(
        company_id=company.id, status="todo", label="Design", created_by=BY
    )
    db.add(column)
    db.commit()
    row = _bound(db, company, "acme.design", column=column.id)
    placed, plain = _item(db, sprint), _item(db, sprint)
    placed.board_column_id = column.id
    db.add(placed)
    db.commit()
    body = _get(test_client, db, placed, company)
    assert (body["resolved_from"], body["binding"]["column"]) == ("bound", "Design")
    # A bound name applies only where it is bound: the own column keeps the built-in.
    assert _get(test_client, db, plain, company)["source"] == "builtin"

    pin = _claimed(db, placed)
    assert (pin.definition_id, pin.binding_id) == (row.id, body["binding"]["id"])
    assert _claimed(db, plain) is None
    claim = db.exec(
        select(TaskEvent).where(
            TaskEvent.task_id == placed.id, TaskEvent.event_type == "claimed"
        )
    ).one()
    assert claim.payload["left_board_column_id"] == column.id
    assert db.get(BacklogItem, placed.id).board_column_id is None


def test_resolution_runs_from_the_most_specific_binding_to_the_built_in(db):
    company = _company(db)
    general = _bound(db, company, "acme.general")
    chore = _bound(db, company, "acme.chore", kind="chore")
    # Bound before its first activation: not in force, resolution goes on.
    graph = {**workflows.builtin_for(workflows.WORK), "name": "acme.later"}
    workflow_definitions.draft(db, company.id, graph, by=BY, user_id=None)
    workflow_bindings.bind(
        db,
        company.id,
        workflow_name="acme.later",
        column_id=None,
        kind="spike",
        by=BY,
        user_id=None,
    )

    def resolved(kind):
        return [r.id for r in workflow_engine.resolve(db, company.id, None, kind)[1]]

    assert resolved("chore") == [chore.id]
    assert resolved("feature") == resolved("spike") == [general.id]
    # QA's test-writing kind never takes a binding for any kind.
    assert resolved(workflows.ACCEPTANCE_TESTS_KIND) == []


def test_a_binding_made_after_the_task_started_does_not_apply_to_it(db):
    company = _company(db)
    item = _item(db, _sprint(db, company))
    _bound(db, company, "acme.first", bind=False)  # in force before the claim
    task_events.record(db, item, "claimed", "system", status="in_progress")
    db.commit()
    workflow_bindings.bind(
        db,
        company.id,
        workflow_name="acme.first",
        column_id=None,
        kind=None,
        by=BY,
        user_id=None,
    )
    assert workflow_engine.start_task(db.get_bind(), item.id)
    assert workflow_engine.current_pin(db, item.id) is None


def test_a_pinned_workflows_budgets_replace_the_companys(test_client, db, signing_key):
    company = _company(db)
    sprint = _sprint(db, company)
    _bound(db, company, "acme.tight", limits={"rework": 1, "review_failures": 2})
    pinned, before = _item(db, sprint), _item(db, sprint, status="in_progress")
    _claimed(db, pinned)
    assert qa_review.rework_limit(db, company.id, pinned.id) == 1
    assert qa_review.rework_limit_of(company.id, pinned.id) == 1
    assert workflow_engine.budget(db, pinned.id, "review_failures", 3) == 2
    limits = _get(test_client, db, pinned, company)["limits"]
    assert limits["rework"] == 1 and limits["rework_source"] == "workflow"
    assert (limits["review_failures"], limits["review_failures_source"]) == (
        2,
        "workflow",
    )
    # A task with no pin keeps the company's budgets, as today.
    assert qa_review.rework_limit(db, company.id, before.id) == qa_review.MAX_REWORKS
    assert workflow_engine.budget(db, before.id, "review_failures", 3) == 3
