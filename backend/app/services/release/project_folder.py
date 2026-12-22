"""A company's project folder: what is recorded, and changing it (issue #966).

The folder is the latest ``ProjectDiscovery`` row's ``project_path``: where the
agents read and the worker's deliveries land. ``POST /v1/discover_team`` with a
``company_id`` records one too, but it also asks a model for a team, so
``PUT /v1/companies/{id}/project_folder`` records the folder alone.

A change is refused while work runs (``running``): a delivery resolves the
folder when it lands, so half of a task would be read from one folder and
written to the other. Tasks of a planned or paused sprint that already ran,
and a closed sprint whose integration waits, have their branches and
worktrees in the old folder (``open_work``). Nothing moves or deletes them, so
the change needs the person's word that they stay behind.

What the company remembers about the old folder goes with it: the manifests
its last installs saw (another folder has nothing installed) and the base
branch. The Git workflow follows what the daemon observed, as at creation
(``git_setup``). Every change is audited with the old and the new path.
"""

from __future__ import annotations

import json
from typing import Any

from models import BacklogItem, Company, ProjectDiscovery, Sprint
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun
from models.integration import WAITS_FOR_A_PERSON
from sqlmodel import Session, select

from services.loop import sprint_control
from services.platform.agent_service import AgentService
from services.release import git_setup, integration_state
from services.workspace import sandbox
from services.workspace.workspace_daemon import (
    DaemonError,
    DaemonUnavailable,
    inspect_project,
    without_snapshot,
)

CHANGED = "project_folder_changed"
RUNNING = "work_running"
OPEN_WORK = "open_work"


class FolderRefused(Exception):
    """The folder cannot change now; ``detail`` is the 409's body."""

    def __init__(self, code: str, message: str, sprints: list[dict[str, Any]]):
        super().__init__(message)
        self.detail = {"code": code, "message": message, "sprints": sprints}


def _brief(sprint: Sprint, tasks: int = 0) -> dict[str, Any]:
    return {"id": sprint.id, "name": sprint.sprint_name, "tasks": tasks}


def _sprints(session: Session, company_id: int) -> list[Sprint]:
    return list(
        session.exec(
            select(Sprint).where(Sprint.company_id == company_id).order_by(Sprint.id)
        ).all()
    )


def running(session: Session, company_id: int) -> list[dict[str, Any]]:
    """The sprints with work that may write to the folder now: a running
    sprint, a task still in progress in a halted one, an integration."""
    sprints = _sprints(session, company_id)
    ids = [s.id for s in sprints if s.id is not None]
    busy = set(
        session.exec(
            select(BacklogItem.sprint_id).where(
                BacklogItem.sprint_id.in_(ids or [-1]),
                BacklogItem.status == "in_progress",
            )
        ).all()
    )
    integrations = integration_state.latest_statuses(session, ids)
    return [
        _brief(s)
        for s in sprints
        if s.status in (sprint_control.ACTIVE, "needs_split")
        or (s.status == sprint_control.PAUSED and s.id in busy)
        or integrations.get(s.id) == "running"
    ]


def open_work(session: Session, company_id: int) -> list[dict[str, Any]]:
    """The unfinished sprints whose tasks already ran in the folder, with how
    many did, and the closed ones whose integration waits for a person."""
    sprints = _sprints(session, company_id)
    refs = set(
        session.exec(
            select(AgentRun.external_ref).where(
                AgentRun.company_id == company_id,
                AgentRun.producer == TASK_WORKER_PRODUCER,
            )
        ).all()
    )
    integrations = integration_state.latest_statuses(
        session, [s.id for s in sprints if s.id is not None]
    )
    found = []
    for sprint in sprints:
        waits = integrations.get(sprint.id, "") in WAITS_FOR_A_PERSON
        halted = sprint.status in (sprint_control.PLANNED, sprint_control.PAUSED)
        if not (waits or halted):
            continue
        tasks = session.exec(
            select(BacklogItem.id).where(BacklogItem.sprint_id == sprint.id)
        ).all()
        ran = sum(1 for task_id in tasks if f"task-{task_id}" in refs)
        if ran or waits:
            found.append(_brief(sprint, ran))
    return found


def view(session: Session, company_id: int) -> dict[str, Any]:
    """The recorded folder and what a change would meet."""
    path = sandbox.project_path(session, company_id)
    return {
        "company_id": company_id,
        "path": path,
        "running": running(session, company_id) if path else [],
        "open_work": open_work(session, company_id) if path else [],
    }


async def check(nats_client: Any, path: str) -> dict[str, Any]:
    """What the daemon sees at *path* now: ``observed`` with the folder,
    ``refused`` with the daemon's reason, or ``unknown`` when none answered."""
    try:
        project = await inspect_project(nats_client, path)
    except DaemonUnavailable as exc:
        return {"state": "unknown", "reason": str(exc), "project": None}
    except DaemonError as exc:
        return {"state": "refused", "reason": exc.message, "project": None}
    return {"state": "observed", "reason": None, "project": without_snapshot(project)}


def guard(
    session: Session, company_id: int, path: str, leave_open_work: bool = False
) -> bool:
    """Whether recording *path* changes the company's folder; ``FolderRefused``
    when it would and work holds it. A first folder leaves nothing behind."""
    current = sandbox.project_path(session, company_id)
    if current == path:
        return False
    if current is None:
        return True
    busy = running(session, company_id)
    if busy:
        raise FolderRefused(
            RUNNING,
            "A sprint is running in the current folder. Pause it and wait for "
            "its tasks in progress to finish, then change the folder.",
            busy,
        )
    behind = open_work(session, company_id)
    if behind and not leave_open_work:
        raise FolderRefused(
            OPEN_WORK,
            "Unfinished sprints have work in the current folder. Their "
            "branches and worktrees stay there; confirm that to change it.",
            behind,
        )
    return True


def settle(
    session: Session,
    company: Company,
    before: str | None,
    project: dict[str, Any] | None,
    path: str,
    *,
    by: str,
    user_id: int | None,
    token_id: int | None = None,
) -> None:
    """The company's settings after its folder moved from *before* to *path*,
    and the audit row; the caller commits."""
    company.git_workflow = git_setup.workflow_for(
        git_setup.is_repository(project, path), None
    )
    company.dependency_installs = None
    dropped_base = company.git_base_branch if before else None
    if before:
        company.git_base_branch = None
    session.add(company)
    AgentService().audit_interaction(
        session=session,
        company_id=company.id,
        interaction_id=f"company:{company.id}:project-folder",
        agent_id=f"human:{by}",
        action=CHANGED,
        details={
            "company_id": str(company.id),
            "user_id": user_id,
            "token_id": token_id,
            "before": before,
        },
        result={
            "path": path,
            "git_workflow": company.git_workflow,
            "git_base_branch_dropped": dropped_base,
            "open_work_left": open_work(session, company.id) if before else [],
        },
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def change(
    session: Session,
    company: Company,
    project: dict[str, Any],
    stack: dict[str, Any] | None,
    *,
    leave_open_work: bool,
    **actor: Any,
) -> bool:
    """Record the folder the daemon observed; whether it changed. Commits."""
    path = str(project["path"])
    before = sandbox.project_path(session, company.id)
    if not guard(session, company.id, path, leave_open_work):
        return False
    session.add(
        ProjectDiscovery(
            company_id=company.id,
            project_path=path,
            detected_stack=json.dumps(stack) if stack else None,
        )
    )
    settle(session, company, before, project, path, **actor)
    session.commit()
    return True
