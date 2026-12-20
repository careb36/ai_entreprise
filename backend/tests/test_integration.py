"""Integration planning for a sprint's task branches (services.release.integration)."""

import asyncio
import secrets

import pytest
from models import (
    AuditLog,
    BacklogItem,
    Company,
    ReleaseWorkflowRun,
    Sprint,
    WorkflowDefinition,
)
from models.integration import SprintIntegration
from services.contracts import workflow_plan, workflows
from services.loop import workflow_bindings, workflow_definitions, workflow_release
from services.release import integration, integration_jobs, workflow_runs
from services.tasks import task_events
from sqlmodel import select


def _company(session):
    company = Company(company_name=f"C {secrets.token_hex(3)}", autonomy_level=2)
    session.add(company)
    session.commit()
    return company


def test_plan_lists_branches_in_dependency_order(sqlite_session):
    company = _company(sqlite_session)
    sprint = Sprint(company_id=company.id, sprint_name="S1", scope_size="S")
    session = sqlite_session
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    a = BacklogItem(sprint_id=sprint.id, title="A", depends_on=[])
    b = BacklogItem(sprint_id=sprint.id, title="B", depends_on=[])
    session.add(a)
    session.add(b)
    session.commit()
    session.refresh(a)
    session.refresh(b)
    b.depends_on = [a.id]
    session.add(b)
    session.commit()

    plan = integration.plan(session, sprint.id)
    assert plan["integration_branch"] == f"fabrique/sprint-{sprint.id}"
    assert [t["task_id"] for t in plan["task_branches"]] == plan["merge_order"]
    # A must come before B.
    assert plan["merge_order"].index(a.id) < plan["merge_order"].index(b.id)
    assert plan["task_branches"][0]["branch"].startswith("fabrique/task-")

    # Reversed input still orders by dependency.
    ordered = integration._topological([b, a])
    assert [i.id for i in ordered] == [a.id, b.id]


# --- after-done and sprint workflows (issue #829 slice 8) ---------------------
# ``contracts/workflow_release_plan``, ``loop/workflow_release`` (the pin) and
# ``release/workflow_runs`` (the steps), with the daemon and the draft request
# stood in for: nothing here moves a task.

BY = "owner@example.test"


def _step(key, kind, after=()):
    return {"key": key, "type": kind, "after": list(after), "config": {}}


AFTER_DONE = {
    "name": "acme.after",
    "lifecycle": "after_done",
    "steps": [_step("publish", "publish"), _step("ping", "notify", ["publish"])],
}
SPRINT = {
    "name": "acme.sprint",
    "lifecycle": "sprint_close",
    "steps": [_step("integrate", "integrate"), _step("ping", "notify", ["integrate"])],
}


def test_the_engine_plans_after_done_and_sprint_workflows():
    plan = workflow_plan.plan(AFTER_DONE)
    assert plan["runs"] and plan["order"] == ["publish", "ping"]
    assert plan["steps"][1] == {"key": "ping", "type": "notify", "after": ["publish"]}
    assert workflow_plan.plan(workflows.builtin_for(workflows.SPRINT_CLOSE))["runs"]

    def reasons(definition):
        return [r["reason"] for r in workflow_plan.plan(definition)["refusals"]]

    twice = [*AFTER_DONE["steps"], _step("again", "publish", ["publish"])]
    assert reasons({**AFTER_DONE, "steps": twice}) == ["engine_step_count"]
    waits = [_step("ping", "notify"), _step("publish", "publish", ["ping"])]
    assert reasons({**AFTER_DONE, "steps": waits}) == ["engine_after_notify"]
    assert reasons({**AFTER_DONE, "steps": [_step("i", "integrate")]}) == [
        "engine_step_type"
    ]
    assert reasons({**SPRINT, "steps": [_step("ping", "notify")]}) == [
        "engine_step_count"
    ]
    # Nothing waits for a step that never becomes ready.
    loop = [_step("a", "notify", ["b"]), _step("b", "notify", ["a"])]
    assert "engine_unready" in reasons({**AFTER_DONE, "steps": loop})


def _company_sprint(session, forge="none"):
    company = _company(session)
    company.forge_policy = forge
    session.add(company)
    sprint = Sprint(company_id=company.id, sprint_name="S", scope_size="S")
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    return company, sprint


def _active(session, company, graph):
    row = workflow_definitions.draft(session, company.id, graph, by=BY, user_id=None)
    return workflow_definitions.activate(session, row, by=BY, user_id=None)


def _bind(session, company, name, point, kind=None):
    return workflow_bindings.bind(
        session,
        company.id,
        workflow_name=name,
        column_id=None,
        kind=kind,
        point=point,
        by=BY,
        user_id=None,
    )


def _close(session, item):
    event = task_events.record(
        session, item, "closed_on_evidence", task_events.SYSTEM, status="done"
    )
    session.commit()
    return event


def _runs(session, **where):
    query = select(ReleaseWorkflowRun)
    for name, value in where.items():
        query = query.where(getattr(ReleaseWorkflowRun, name) == value)
    return session.exec(query.order_by(ReleaseWorkflowRun.id)).all()


def test_only_the_owner_s_binding_of_the_matching_lifecycle_puts_one_in_force(
    sqlite_session,
):
    company, _ = _company_sprint(sqlite_session)
    _active(sqlite_session, company, AFTER_DONE)
    _active(sqlite_session, company, SPRINT)

    def refused(name, point, **extra):
        with pytest.raises(workflow_bindings.BindingRefused) as caught:
            workflow_bindings.bind(
                sqlite_session,
                company.id,
                workflow_name=name,
                column_id=extra.get("column_id"),
                kind=extra.get("kind"),
                point=point,
                by=BY,
                user_id=None,
            )
        return caught.value.detail["reason"]

    assert refused("acme.sprint", "done") == "lifecycle_mismatch"
    assert refused("acme.after", "todo") == "lifecycle_mismatch"
    assert refused("acme.sprint", "sprint_close", kind="chore") == "kind_invalid"
    assert refused("acme.after", "nowhere") == "point_invalid"
    # Nothing bound: nothing runs after done, and the sprint runs the built-in.
    assert workflow_bindings.resolve_point(sqlite_session, company.id, "done") is None
    _bind(sqlite_session, company, "acme.after", "done")
    _bind(sqlite_session, company, "acme.sprint", "sprint_close")
    done = workflow_bindings.resolve_point(sqlite_session, company.id, "done", "chore")
    close = workflow_bindings.resolve_point(sqlite_session, company.id, "sprint_close")
    assert done[1].name == "acme.after" and close[1].name == "acme.sprint"
    # A bound version is not retired until it is unbound (Flow's rule).
    row = workflow_definitions.active_of(sqlite_session, company.id, "acme.after")
    with pytest.raises(workflow_definitions.WorkflowRefused):
        workflow_definitions.deactivate(sqlite_session, row, by=BY)


def test_a_task_closed_after_the_binding_runs_its_after_done_steps_once(
    sqlite_session, monkeypatch
):
    company, sprint = _company_sprint(sqlite_session)
    earlier = BacklogItem(sprint_id=sprint.id, title="Before", status="in_review")
    item = BacklogItem(sprint_id=sprint.id, title="After", status="in_review")
    sqlite_session.add_all([earlier, item])
    sqlite_session.commit()
    _close(sqlite_session, earlier)
    _active(sqlite_session, company, AFTER_DONE)
    _bind(sqlite_session, company, "acme.after", "done")
    event = _close(sqlite_session, item)

    engine = sqlite_session.get_bind()
    asyncio.run(workflow_runs.sweep(None, engine))
    asyncio.run(workflow_runs.sweep(None, engine))
    sqlite_session.expire_all()
    # The task closed before the binding keeps today's: nothing.
    assert _runs(sqlite_session, task_id=earlier.id) == []
    [run] = _runs(sqlite_session, task_id=item.id)
    assert run.trigger == workflow_release.after_done_trigger(item.id, event.id)
    assert (run.state, run.name, run.version) == ("done", "acme.after", 1)
    publish, ping = run.steps
    # No run to publish, and the forge policy keeps it local either way.
    assert (publish["state"], publish["outcome"]["outcome"]) == (
        "done",
        "not_published",
    )
    assert ping["outcome"] == {
        "outcome": "notified",
        "follows": {"publish": publish["outcome"]},
    }
    # The task never leaves done.
    assert sqlite_session.get(BacklogItem, item.id).status == "done"
    view = workflow_release.task_after_done(sqlite_session, item, company.id)
    assert view["applies"]["name"] == "acme.after" and view["runs"][0]["intact"]


def test_a_pin_whose_digest_no_longer_holds_is_refused_never_half_run(
    sqlite_session,
):
    company, sprint = _company_sprint(sqlite_session)
    item = BacklogItem(sprint_id=sprint.id, title="T", status="in_review")
    sqlite_session.add(item)
    sqlite_session.commit()
    row = _active(sqlite_session, company, AFTER_DONE)
    _bind(sqlite_session, company, "acme.after", "done")
    _close(sqlite_session, item)
    [run_id] = workflow_release.pin_due_after_done(sqlite_session)
    # The stored version changed behind the backend's back.
    stored = sqlite_session.get(WorkflowDefinition, row.id)
    stored.graph = {**stored.graph, "steps": stored.graph["steps"][:1]}
    sqlite_session.add(stored)
    sqlite_session.commit()

    asyncio.run(workflow_runs.advance(None, sqlite_session.get_bind(), run_id))
    sqlite_session.expire_all()
    run = sqlite_session.get(ReleaseWorkflowRun, run_id)
    assert (run.state, run.reason) == ("refused", "digest_mismatch")
    assert all(s["state"] == "pending" for s in run.steps)
    assert sqlite_session.get(BacklogItem, item.id).status == "done"
    assert sqlite_session.exec(
        select(AuditLog).where(
            AuditLog.company_id == company.id,
            AuditLog.action == "workflow_refused",
        )
    ).first()


def test_with_nothing_bound_the_sprint_s_close_runs_today_s_draft_request(
    sqlite_session, monkeypatch
):
    _, sprint = _company_sprint(sqlite_session)
    asked = []

    async def after_integration(nats_client, engine, sprint_id):
        asked.append(sprint_id)
        return {"status": "published", "reason": "https://example.test/pr/1"}

    monkeypatch.setattr(
        workflow_runs.auto_publish, "after_integration", after_integration
    )
    engine = sqlite_session.get_bind()
    assert workflow_release.pin_sprint(sqlite_session, sprint.id, 1) is None
    asyncio.run(workflow_runs.after_integration(None, engine, sprint.id, 1))
    assert asked == [sprint.id] and _runs(sqlite_session, sprint_id=sprint.id) == []
    assert workflow_release.sprint_view(sqlite_session, sprint)["source"] == "builtin"


def _job(session, company, sprint, status="running"):
    job = SprintIntegration(
        company_id=company.id,
        sprint_id=sprint.id,
        trigger="sprint_closed",
        requested_by="task_worker",
        status=status,
        branch=f"fabrique/sprint-{sprint.id}",
        base="main",
        tasks=[],
        details={},
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def test_a_bound_sprint_workflow_pins_at_close_and_waits_for_the_integration(
    sqlite_session, monkeypatch
):
    company, sprint = _company_sprint(sqlite_session)
    _active(sqlite_session, company, SPRINT)
    _bind(sqlite_session, company, "acme.sprint", "sprint_close")
    asked = []

    async def after_integration(nats_client, engine, sprint_id):
        asked.append(sprint_id)
        return {"status": "published", "reason": ""}

    monkeypatch.setattr(
        workflow_runs.auto_publish, "after_integration", after_integration
    )
    job = _job(sqlite_session, company, sprint)
    run = workflow_release.pin_sprint(sqlite_session, sprint.id, job.id)
    assert workflow_release.pin_sprint(sqlite_session, sprint.id, job.id).id == run.id
    engine = sqlite_session.get_bind()
    asyncio.run(workflow_runs.after_integration(None, engine, sprint.id, job.id))
    sqlite_session.expire_all()
    assert [
        s["state"] for s in sqlite_session.get(ReleaseWorkflowRun, run.id).steps
    ] == [
        "pending",
        "pending",
    ]
    job = sqlite_session.get(SprintIntegration, job.id)
    job.status = "tests_passed"
    sqlite_session.add(job)
    sqlite_session.commit()
    asyncio.run(workflow_runs.sweep(None, engine))
    sqlite_session.expire_all()
    run = sqlite_session.get(ReleaseWorkflowRun, run.id)
    assert run.state == "done"
    assert run.steps[0]["outcome"] == {
        "outcome": "tests_passed",
        "integration_id": job.id,
    }
    # Without a publish step, no draft request opens, whatever the policy.
    assert asked == []
    view = workflow_release.sprint_view(sqlite_session, sprint)
    assert view["source"] == "stored" and view["runs"][0]["id"] == run.id


def test_a_sprint_workflow_that_cannot_run_leaves_the_integration_to_a_person(
    sqlite_session,
):
    company, sprint = _company_sprint(sqlite_session)
    row = _active(sqlite_session, company, SPRINT)
    _bind(sqlite_session, company, "acme.sprint", "sprint_close")
    row.graph_sha256 = "0" * 64
    sqlite_session.add(row)
    sqlite_session.commit()
    job = _job(sqlite_session, company, sprint)
    assert integration_jobs._pin_workflow(sqlite_session, job) is None
    sqlite_session.expire_all()
    job = sqlite_session.get(SprintIntegration, job.id)
    assert job.status == "error" and "integrate by hand" in job.details["reason"]
    [run] = _runs(sqlite_session, sprint_id=sprint.id)
    assert (run.state, run.reason) == ("refused", "digest_mismatch")
