"""After-done and sprint workflows: resolved, pinned when their run starts and
checked before every step (``docs/WORKFLOWS.md`` §3.5 and §7.11, slice 8;
issue #829).

- **What applies.** Only a binding puts one in force: the ``done`` point's
  binding for the task's kind, then for any kind, or the sprint's close's
  binding (``workflow_bindings.resolve_point``), with the name's active
  version. Nothing bound: an after-done point runs nothing and the sprint
  runs today's integration and draft request, through today's code, and
  nothing is written here.
- **The pin** (``pin``): a ``ReleaseWorkflowRun`` with the definition's id,
  name, version, graph and the sha256 the backend computed, and what started
  it (``trigger``, unique). An after-done run starts at the task's ``done``
  event, for a task closed after the binding was made and the version
  activated (§9 decision 6); a sprint's at its integration job, written at
  the close (§3.5: a sprint workflow pins its version at close).
- **Checked before every step** (``checked``): the pinned graph's sha256 is
  recomputed against the pin and the stored version, and
  ``contracts/workflow_plan`` asked again (``workflow_engine.check``). A
  mismatch or a definition the engine cannot run ends the run ``refused``,
  audited ``workflow_refused``; nothing is half-run, and the task stays
  ``done`` (a failure here never moves a task).
- **Readers** (``sprint_view``, ``task_after_done``): what applies and each
  run's steps with their outcomes, for ``GET /v1/sprints/{id}/workflow`` and
  the task page's Workflow panel.

The release context runs the steps (``release/workflow_runs``) and reaches
this module through ``sprint_control``, the loop's public interface. This
module never moves a task.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from config import settings
from logging_config import setup_logger
from models import (
    BacklogItem,
    ReleaseWorkflowRun,
    Sprint,
    TaskEvent,
    WorkflowBinding,
    WorkflowDefinition,
)
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from services.contracts import workflow_validation, workflows
from services.loop import workflow_bindings, workflow_engine
from services.platform.agent_service import AgentService

logger = setup_logger("fabrique-workflow-release")

RUNNING, DONE, REFUSED = "running", "done", "refused"
PENDING = "pending"
# How many task closes one sweep pins at most.
DUE_LIMIT = 50


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _naive(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def after_done_trigger(task_id: int, event_id: int) -> str:
    return f"{workflows.AFTER_DONE}:{task_id}:{event_id}"


def sprint_trigger(sprint_id: int, integration_id: int) -> str:
    return f"{workflows.SPRINT_CLOSE}:{sprint_id}:{integration_id}"


def by_trigger(session: Session, trigger: str) -> ReleaseWorkflowRun | None:
    return session.exec(
        select(ReleaseWorkflowRun).where(ReleaseWorkflowRun.trigger == trigger)
    ).first()


def _audit_refused(
    session: Session, run: ReleaseWorkflowRun, reason: str, detail: str
) -> None:
    AgentService().audit_interaction(
        session=session,
        company_id=run.company_id,
        interaction_id=(
            f"task:{run.task_id}:workflow"
            if run.task_id is not None
            else f"sprint:{run.sprint_id}:workflow"
        ),
        agent_id="system:workflow-engine",
        action="workflow_refused",
        details={
            "lifecycle": run.lifecycle,
            "sprint_id": run.sprint_id,
            "task_id": run.task_id,
            "reason": reason,
        },
        result={"name": run.name, "version": run.version, "detail": detail},
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )
    logger.warning(
        "Workflow %s v%s refused (%s): %s", run.name, run.version, reason, detail
    )


def _refuse(
    session: Session, run: ReleaseWorkflowRun, error: workflow_engine.CannotRun
) -> None:
    run.state, run.reason, run.ended_at = REFUSED, error.reason, _now()
    run.leased_until = None
    session.add(run)
    _audit_refused(session, run, error.reason, error.detail)


def checked(session: Session, run: ReleaseWorkflowRun) -> dict[str, Any] | None:
    """The plan of *run*, after its digest is recomputed against the pin and
    the stored version; ``None`` when it cannot run, the run then ended
    ``refused`` and audited (the caller commits)."""
    try:
        return workflow_engine.check(session, run)  # type: ignore[arg-type]
    except workflow_engine.CannotRun as error:
        _refuse(session, run, error)
        return None


def pin(
    session: Session,
    *,
    lifecycle: str,
    sprint: Sprint,
    binding: WorkflowBinding,
    row: WorkflowDefinition,
    trigger: str,
    task_id: int | None = None,
    trigger_event_id: int | None = None,
    integration_id: int | None = None,
) -> ReleaseWorkflowRun | None:
    """Pin *row* on a new run (committed); ``None`` when another replica
    started this trigger's run first. A run that cannot start is stored
    ``refused``."""
    run = ReleaseWorkflowRun(
        company_id=sprint.company_id,
        lifecycle=lifecycle,
        sprint_id=sprint.id,
        task_id=task_id,
        definition_id=row.id,
        name=row.name,
        version=row.version,
        graph=row.graph,
        graph_sha256=row.graph_sha256,
        binding_id=binding.id,
        trigger=trigger,
        trigger_event_id=trigger_event_id,
        integration_id=integration_id,
    )
    plan = checked(session, run)
    if plan is not None:
        run.steps = [{**step, "state": PENDING} for step in plan["steps"]]
    session.add(run)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return None
    session.refresh(run)
    return run


def pin_sprint(
    session: Session, sprint_id: int, integration_id: int
) -> ReleaseWorkflowRun | None:
    """At the sprint's close, its integration job written: the sprint
    workflow's run, or ``None`` when nothing is bound (the built-in)."""
    sprint = session.get(Sprint, sprint_id)
    if sprint is None:
        return None
    trigger = sprint_trigger(sprint_id, integration_id)
    if (run := by_trigger(session, trigger)) is not None:
        return run
    resolved = workflow_bindings.resolve_point(
        session, sprint.company_id, workflow_bindings.SPRINT_CLOSE
    )
    if resolved is None:
        return None
    return pin(
        session,
        lifecycle=workflows.SPRINT_CLOSE,
        sprint=sprint,
        binding=resolved[0],
        row=resolved[1],
        trigger=trigger,
        integration_id=integration_id,
    ) or by_trigger(session, trigger)


def _closes_since(
    session: Session, company_id: int, since: datetime
) -> list[TaskEvent]:
    return list(
        session.exec(
            select(TaskEvent)
            .where(
                TaskEvent.company_id == company_id,
                TaskEvent.task_status == "done",
                TaskEvent.created_at >= since,  # type: ignore[operator]
            )
            .order_by(TaskEvent.id)  # type: ignore[arg-type]
        ).all()
    )


def _still_done(session: Session, item: BacklogItem | None, event: TaskEvent) -> bool:
    """*event* is the close the task still stands on: no status change since."""
    if item is None or item.status != "done":
        return False
    later = session.exec(
        select(TaskEvent.id).where(
            TaskEvent.task_id == item.id,
            TaskEvent.id > event.id,  # type: ignore[operator]
            TaskEvent.task_status.is_not(None),  # type: ignore[union-attr]
        )
    ).first()
    return later is None


def pin_due_after_done(session: Session, limit: int = DUE_LIMIT) -> list[int]:
    """Pin an after-done run for each task that closed ``done`` under a
    ``done`` binding in force, after the binding and the version's
    activation, and has none yet; the new runs' ids."""
    bound = session.exec(
        select(WorkflowBinding).where(WorkflowBinding.point == workflow_bindings.DONE)
    ).all()
    started: list[int] = []
    for binding in bound:
        row = workflow_bindings.active_of(
            session, binding.company_id, binding.workflow_name
        )
        if row is None or row.lifecycle != workflows.AFTER_DONE:
            continue
        since = max(
            t for t in (_naive(binding.created_at), _naive(row.activated_at)) if t
        )
        known = set(
            session.exec(
                select(ReleaseWorkflowRun.trigger).where(
                    ReleaseWorkflowRun.company_id == binding.company_id,
                    ReleaseWorkflowRun.lifecycle == workflows.AFTER_DONE,
                )
            ).all()
        )
        for event in _closes_since(session, binding.company_id, since):
            if len(started) >= limit:
                return started
            trigger = after_done_trigger(event.task_id or 0, event.id or 0)
            item = session.get(BacklogItem, event.task_id)
            if trigger in known or not _still_done(session, item, event):
                continue
            resolved = workflow_bindings.resolve_point(
                session, binding.company_id, workflow_bindings.DONE, item.kind
            )
            if resolved is None or resolved[0].id != binding.id:
                continue  # a more specific binding runs it
            sprint = session.get(Sprint, item.sprint_id)
            if sprint is None:
                continue
            run = pin(
                session,
                lifecycle=workflows.AFTER_DONE,
                sprint=sprint,
                binding=binding,
                row=row,
                trigger=trigger,
                task_id=item.id,
                trigger_event_id=event.id,
            )
            known.add(trigger)
            if run is not None:
                started.append(run.id)
    return started


# --- readers -----------------------------------------------------------------


def serialize_run(run: ReleaseWorkflowRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "lifecycle": run.lifecycle,
        "sprint_id": run.sprint_id,
        "task_id": run.task_id,
        "definition_id": run.definition_id,
        "name": run.name,
        "version": run.version,
        "graph_sha256": run.graph_sha256,
        "intact": workflows.definition_sha256(run.graph or {}) == run.graph_sha256,
        "binding_id": run.binding_id,
        "trigger_event_id": run.trigger_event_id,
        "integration_id": run.integration_id,
        "state": run.state,
        "reason": run.reason,
        "steps": list(run.steps or []),
        "started_at": _iso(run.started_at),
        "ended_at": _iso(run.ended_at),
    }


def _runs(session: Session, **where: Any) -> list[ReleaseWorkflowRun]:
    query = select(ReleaseWorkflowRun)
    for name, value in where.items():
        query = query.where(getattr(ReleaseWorkflowRun, name) == value)
    return list(session.exec(query.order_by(ReleaseWorkflowRun.id.desc())).all())  # type: ignore[union-attr]


def _applies(resolved: Any) -> dict[str, Any] | None:
    if resolved is None:
        return None
    binding, row = resolved
    return {
        "binding_id": binding.id,
        "kind": binding.kind,
        "definition_id": row.id,
        "name": row.name,
        "version": row.version,
        "graph_sha256": row.graph_sha256,
        "definition": row.graph,
    }


def task_after_done(session: Session, item: BacklogItem, company_id: int) -> dict:
    """The after-done workflow a close of *item* would run now, and its runs."""
    resolved = workflow_bindings.resolve_point(
        session, company_id, workflow_bindings.DONE, item.kind
    )
    return {
        "applies": _applies(resolved),
        "runs": [serialize_run(r) for r in _runs(session, task_id=item.id)],
    }


def sprint_view(session: Session, sprint: Sprint) -> dict[str, Any]:
    """The sprint workflow that applies at the close, and the sprint's runs."""
    resolved = workflow_bindings.resolve_point(
        session, sprint.company_id, workflow_bindings.SPRINT_CLOSE
    )
    applies = _applies(resolved)
    tests = bool(settings.DELIVERY_TESTS_ENABLED)
    definition = (
        applies["definition"]
        if applies
        else workflows.builtin_for(workflows.SPRINT_CLOSE, delivery_tests=tests)
    )
    validation = workflow_validation.validate(definition, delivery_tests=tests)
    return {
        "sprint_id": sprint.id,
        "source": "stored" if applies else "builtin",
        "applies": applies,
        "definition": definition,
        "definition_sha256": workflows.definition_sha256(definition),
        "validation": {k: validation[k] for k in ("valid", "refusals", "notes")},
        "runs": [
            serialize_run(r)
            for r in _runs(
                session, sprint_id=sprint.id, lifecycle=workflows.SPRINT_CLOSE
            )
        ],
    }
