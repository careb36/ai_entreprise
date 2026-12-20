"""Running after-done and sprint workflows (``docs/WORKFLOWS.md`` §3.1, §3.5 and
§7.11, slice 8; issue #829).

The loop pins a run (``loop/workflow_release``, through ``sprint_control``):
an after-done one when a task closed ``done`` under a binding of the
``done`` point, a sprint one when the sprint closed under a binding of its
close. This module runs its steps in the plan's order, each once every step
it waits for finished, and records each step's outcome on the run:

- ``integrate``: the sprint's integration, which ``integration_jobs`` runs
  as today. The step finishes when the latest integration since the run's
  job settled (anything but ``pending`` or ``running``), with its status.
- ``publish``: at the sprint's close, today's draft request
  (``auto_publish.after_integration``: only an integration that passed its
  suite, under the forge policy); after done, the task's branch as a draft
  request (``git_publish``): only the task's latest run, only when its
  latest Verification is ``verified``, under the forge policy, and never a
  commit already published. A daemon that does not answer leaves the step
  pending, retried at the next sweep: an infrastructure retry, never
  counted (§3.4).
- ``notify``: recorded on the run with the outcomes of the steps it
  follows; the webhook's watcher (``integrations/webhooks``) turns it into a
  ``workflow_notify`` delivery in the same transaction.

A step's outcome is a record, never a verdict on the task: nothing here
moves a task, and a failure is kept on the run (§3.1). Before every step the
pin is checked again (``sprint_control.checked_release_run``); a mismatch
ends the run ``refused``, never half-run. A replica advances a run only
under its lease (a conditional update), so two never run one step at once;
a run whose lease lapsed is advanced again by the sweep, and a publish is
read back (the commit already published) before it is sent again.

Taken from Aixle Flow (Apache 2.0), read as data only: the database as the
authority, wake-ups that are not verdicts, and the version pinned on each run.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from logging_config import setup_logger
from models import ReleaseWorkflowRun, Sprint
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from models.integration import SprintIntegration
from models.review import RunPublication
from sqlalchemy import or_, update
from sqlmodel import Session, select

from services.contracts import workflow_release_plan as release_plan
from services.contracts import workflows
from services.loop import sprint_control
from services.release import auto_publish
from services.release.git_publish import (
    PublishRefused,
    publish_spec,
    record_publication,
)
from services.workspace import workspace_daemon

logger = setup_logger(__name__)

RUNNING, DONE = "running", "done"
LEASE_SECONDS = 300
SWEEP_SECONDS = 30.0
PUBLISH_TIMEOUT_SECONDS = 150.0
PUBLISHED_BY = "La Fabrique, after the task closed"
AGENT_ID = "system:after_done"
OPEN = ("pending", "running")
WAIT = None  # a step that cannot finish yet: tried again at the next advance


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _lease(engine: Any, run_id: int) -> bool:
    """Take the run for one advance, unless another replica holds it."""
    now = _now()
    with Session(engine) as session:
        moved = session.exec(
            update(ReleaseWorkflowRun)
            .where(
                ReleaseWorkflowRun.id == run_id,
                ReleaseWorkflowRun.state == RUNNING,
                or_(
                    ReleaseWorkflowRun.leased_until.is_(None),  # type: ignore[union-attr]
                    ReleaseWorkflowRun.leased_until < now,  # type: ignore[operator]
                ),
            )
            .values(leased_until=now + timedelta(seconds=LEASE_SECONDS))
        )
        session.commit()
        return moved.rowcount == 1


def _unlease(engine: Any, run_id: int) -> None:
    with Session(engine) as session:
        session.exec(
            update(ReleaseWorkflowRun)
            .where(ReleaseWorkflowRun.id == run_id)
            .values(leased_until=None)
        )
        session.commit()


def _ready(engine: Any, run_id: int) -> list[dict[str, Any]]:
    """The steps ready to run, in order, after the pin is checked again; none
    when nothing is ready (the run is then ``done`` if every step is)."""
    with Session(engine) as session:
        run = session.get(ReleaseWorkflowRun, run_id)
        if run is None or run.state != RUNNING:
            return []
        plan = sprint_control.checked_release_run(session, run)
        if plan is None:
            session.commit()
            return []
        steps = list(run.steps or [])
        finished = {s["key"] for s in steps if s.get("state") == DONE}
        ready = release_plan.ready(plan["steps"], finished)
        if not ready:
            if finished >= {s["key"] for s in plan["steps"]}:
                run.state, run.ended_at, run.leased_until = DONE, _now(), None
                session.add(run)
                session.commit()
            return []
        return [
            {
                **step,
                "lifecycle": run.lifecycle,
                "sprint_id": run.sprint_id,
                "task_id": run.task_id,
                "integration_id": run.integration_id,
                "follows": {
                    s["key"]: s.get("outcome")
                    for s in steps
                    if s["key"] in step["after"]
                },
            }
            for step in plan["steps"]
            if step["key"] in ready
        ]


def _finish(engine: Any, run_id: int, key: str, outcome: dict[str, Any]) -> None:
    """Record *key* finished with *outcome*: a new list, so the webhook's
    watcher sees which step changed."""
    with Session(engine) as session:
        run = session.get(ReleaseWorkflowRun, run_id)
        if run is None:
            return
        run.steps = [
            {**s, "state": DONE, "outcome": outcome, "finished_at": _now().isoformat()}
            if s["key"] == key
            else dict(s)
            for s in run.steps or []
        ]
        session.add(run)
        session.commit()


def _integrated(engine: Any, sprint_id: int, since_id: int | None) -> dict | None:
    with Session(engine) as session:
        row = session.exec(
            select(SprintIntegration)
            .where(
                SprintIntegration.sprint_id == sprint_id,
                SprintIntegration.id >= (since_id or 0),  # type: ignore[operator]
            )
            .order_by(SprintIntegration.id.desc())  # type: ignore[union-attr]
        ).first()
        if row is None or row.status in OPEN:
            return WAIT
        return {"outcome": row.status, "integration_id": row.id}


def _task_publish_spec(engine: Any, task_id: int) -> tuple[int | None, Any]:
    """The task's latest run and its publish request, or why it is not sent."""
    with Session(engine) as session:
        run = session.exec(
            select(AgentRun)
            .where(
                AgentRun.external_ref == f"task-{task_id}",
                AgentRun.producer == TASK_WORKER_PRODUCER,
            )
            .order_by(AgentRun.version.desc(), AgentRun.id.desc())  # type: ignore[union-attr]
        ).first()
        if run is None:
            return None, "the task has no run to publish"
        verification = session.exec(
            select(Verification)
            .where(Verification.agent_run_id == run.id)
            .order_by(Verification.id.desc())  # type: ignore[union-attr]
        ).first()
        if verification is None or verification.verdict != "verified":
            return run.id, "the task's latest run is not verified"
        try:
            spec = publish_spec(session, run)
        except PublishRefused as refused:
            return run.id, str(refused.detail or refused)
        published = session.exec(
            select(RunPublication.id).where(
                RunPublication.agent_run_id == run.id,
                RunPublication.commit == spec["commit"],
            )
        ).first()
        if published is not None:
            return run.id, {"already": published}
        return run.id, spec


async def _publish_task(nats_client: Any, engine: Any, task_id: int) -> dict | None:
    run_id, spec = await asyncio.to_thread(_task_publish_spec, engine, task_id)
    if isinstance(spec, str):
        return {"outcome": "not_published", "reason": spec[:300], "run_id": run_id}
    if "already" in spec:
        return {"outcome": "published", "publication_id": spec["already"]}
    try:
        reply = await workspace_daemon.daemon_request(
            nats_client, "workspace.git.publish", spec, PUBLISH_TIMEOUT_SECONDS
        )
    except workspace_daemon.DaemonUnavailable:
        return WAIT
    except workspace_daemon.DaemonError as exc:
        return {"outcome": "failed", "reason": str(exc.message)[:300]}
    try:
        with Session(engine) as session:
            run = session.get(AgentRun, run_id)
            publication = record_publication(
                session,
                run,
                reply,
                published_by=PUBLISHED_BY,
                published_by_user_id=None,
                agent_id=AGENT_ID,
            )
            return {
                "outcome": "published",
                "publication_id": publication.id,
                "url": publication.url,
            }
    except PublishRefused as refused:
        return {"outcome": "failed", "reason": str(refused.detail)[:300]}


async def _run_step(nats_client: Any, engine: Any, step: dict) -> dict | None:
    kind = step["type"]
    if kind == release_plan.NOTIFY:
        return {"outcome": "notified", "follows": step["follows"]}
    if kind == release_plan.INTEGRATE:
        return await asyncio.to_thread(
            _integrated, engine, step["sprint_id"], step["integration_id"]
        )
    if step["lifecycle"] == workflows.SPRINT_CLOSE:
        note = await auto_publish.after_integration(
            nats_client, engine, step["sprint_id"]
        )
        return {"outcome": note.get("status"), "reason": note.get("reason")}
    return await _publish_task(nats_client, engine, step["task_id"])


async def advance(nats_client: Any, engine: Any, run_id: int) -> bool:
    """Run every step of *run_id* that is ready, in order, under its lease;
    whether this replica held it."""
    if not await asyncio.to_thread(_lease, engine, run_id):
        return False
    try:
        progressed = True
        while progressed:
            progressed = False
            # The pin is checked again before each step that runs.
            for step in await asyncio.to_thread(_ready, engine, run_id):
                outcome = await _run_step(nats_client, engine, step)
                if outcome is WAIT:
                    continue  # another ready step may still run
                await asyncio.to_thread(_finish, engine, run_id, step["key"], outcome)
                progressed = True
                break
    finally:
        await asyncio.to_thread(_unlease, engine, run_id)
    return True


def _sprint_run(engine: Any, sprint_id: int, integration_id: int | None) -> int | None:
    if integration_id is None:
        return None
    with Session(engine) as session:
        run = session.exec(
            select(ReleaseWorkflowRun).where(
                ReleaseWorkflowRun.sprint_id == sprint_id,
                ReleaseWorkflowRun.integration_id == integration_id,
                ReleaseWorkflowRun.lifecycle == workflows.SPRINT_CLOSE,
            )
        ).first()
        return run.id if run is not None else None


async def after_integration(
    nats_client: Any, engine: Any, sprint_id: int, integration_id: int | None
) -> None:
    """After the close's integration attempt: the pinned sprint workflow's
    steps, or, with none pinned, today's draft request."""
    run_id = await asyncio.to_thread(_sprint_run, engine, sprint_id, integration_id)
    if run_id is None:
        await auto_publish.after_integration(nats_client, engine, sprint_id)
        return
    await advance(nats_client, engine, run_id)


def _open_runs(engine: Any) -> list[int]:
    now = _now()
    with Session(engine) as session:
        return list(
            session.exec(
                select(ReleaseWorkflowRun.id)
                .join(Sprint, Sprint.id == ReleaseWorkflowRun.sprint_id)
                .where(
                    ReleaseWorkflowRun.state == RUNNING,
                    Sprint.archived_at.is_(None),  # type: ignore[union-attr]
                    or_(
                        ReleaseWorkflowRun.leased_until.is_(None),  # type: ignore[union-attr]
                        ReleaseWorkflowRun.leased_until < now,  # type: ignore[operator]
                    ),
                )
                .order_by(ReleaseWorkflowRun.id)  # type: ignore[arg-type]
            ).all()
        )


def _pin_due(engine: Any) -> list[int]:
    with Session(engine) as session:
        return sprint_control.pin_due_after_done(session)


async def sweep(nats_client: Any, engine: Any) -> int:
    """Pin the after-done runs due, then advance every open run nobody holds;
    how many were advanced here."""
    await asyncio.to_thread(_pin_due, engine)
    advanced = 0
    for run_id in await asyncio.to_thread(_open_runs, engine):
        advanced += await advance(nats_client, engine, run_id)
    return advanced


async def worker(nats_client: Any, engine: Any) -> None:
    """The background worker that sweeps every ``SWEEP_SECONDS``."""
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            await sweep(nats_client, engine)
        except Exception:
            # Kept sweeping on the next round; the error is logged with its trace.
            logger.warning("Workflow runs not advanced", exc_info=True)
