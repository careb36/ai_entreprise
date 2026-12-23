"""A company's project folder (issue #966, ``services/release/project_folder.py``).

- ``GET /v1/companies/{id}/project_folder``  the recorded folder, the work that
  holds it, and, with ``check``, what the daemon sees there now (Viewer)
- ``PUT /v1/companies/{id}/project_folder``  record another one, observed by the
  daemon first (Manager; audited ``project_folder_changed``)
"""

from __future__ import annotations

from typing import Any

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Request
from models import Company, User
from off_loop import on_loop
from pydantic import Field
from schemas import RequestModel
from services.contracts import refusals
from services.platform import sod
from services.release import project_folder
from services.workspace.workspace_daemon import (
    DAEMON_UNAVAILABLE_DETAIL,
    DaemonError,
    DaemonIncompatible,
    DaemonUnavailable,
    inspect_project,
)
from sqlmodel import Session

from routers.company_sync import read_stack

router = APIRouter(prefix="/v1", tags=["Company"])


class ProjectFolderRequest(RequestModel):
    path: str = Field(min_length=1, max_length=4096)
    # The person knows that unfinished work stays in the old folder.
    leave_open_work: bool = False


def _company(session: Session, company_id: int) -> Company:
    company = session.get(Company, company_id)
    if company is None:
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
    return company


def _nats(request: Request) -> Any:
    return getattr(request.app.state, "nats_client", None)


@router.get("/companies/{company_id}/project_folder")
def get_project_folder(
    company_id: int,
    request: Request,
    check: bool = False,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """The company's folder, what holds it, and the daemon's check of it (Viewer)."""
    require_company_role(session, user, company_id, "Viewer")
    _company(session, company_id)
    answer = project_folder.view(session, company_id)
    answer["check"] = (
        on_loop(project_folder.check, _nats(request), answer["path"])
        if check and answer["path"]
        else None
    )
    return answer


@router.put("/companies/{company_id}/project_folder")
def set_project_folder(
    company_id: int,
    req: ProjectFolderRequest,
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Record the company's folder (Manager; audited). The daemon must see it:
    a folder nobody checked is refused, and nothing changes."""
    require_company_role(session, user, company_id, "Manager")
    company = _company(session, company_id)
    try:
        project = on_loop(
            inspect_project, _nats(request), req.path.strip(), snapshot=True
        )
    except DaemonIncompatible as exc:
        raise HTTPException(status_code=503, detail=refusals.of(exc)) from exc
    except DaemonUnavailable as exc:
        raise HTTPException(status_code=503, detail=DAEMON_UNAVAILABLE_DETAIL) from exc
    except DaemonError as exc:
        raise HTTPException(
            status_code=422 if exc.status in {400, 404} else exc.status,
            detail=exc.message,
        ) from exc
    if not project.get("is_dir") or not project.get("path"):
        host = (project.get("host") or {}).get("hostname") or "the workspace machine"
        raise HTTPException(
            status_code=422,
            detail=refusals.say("folder_not_found", host=host, path=req.path.strip()),
        )
    stack = on_loop(read_stack, project)
    actor = sod.actor_of(session, user)
    try:
        changed = project_folder.change(
            session,
            company,
            project,
            stack,
            leave_open_work=req.leave_open_work,
            by=(actor.label if actor else "") or "A person",
            user_id=actor.user_id if actor else None,
            token_id=actor.token_id if actor else None,
        )
    except project_folder.FolderRefused as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    answer = project_folder.view(session, company_id)
    answer["check"] = on_loop(project_folder.check, _nats(request), answer["path"])
    return answer | {"changed": changed, "git_workflow": company.git_workflow}
