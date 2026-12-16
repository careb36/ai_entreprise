"""Workflows: a task's, read-only, and a company's stored definitions
(``docs/WORKFLOWS.md`` §5, slices 1 and 2; issue #829).

- ``GET  /v1/tasks/{id}/workflow``              the definition that applies to a task and where it stands (Viewer; ``loop/workflow_view.py``)
- ``GET  /v1/companies/{id}/workflows``         the company's versions, the built-ins and the closed list of step types (Viewer)
- ``POST /v1/companies/{id}/workflows``         draft the first version of a new name (Manager)
- ``GET  /v1/workflows/{id}``                   one version with its graph and the validator's reading (Viewer)
- ``POST /v1/workflows/{id}/validate``          the validator on the stored version today; writes nothing (Manager)
- ``POST /v1/workflows/{id}/revise``            draft the next version of its name (Manager)
- ``POST /v1/workflows/{id}/activate``          put a version in force (a signed-in Owner; 409 while it is refused)
- ``POST /v1/workflows/{id}/deactivate``        retire the version in force (a signed-in Owner)
- ``POST /v1/workflows/{id}/reject``            close a draft (a signed-in Owner)

Activation, deactivation and rejection are a signed-in human Owner's: an
API token is refused like a Manager, and the Manager agent never does them
(``change_workflow`` is in ``ALWAYS_ESCALATE``; §9 decision 2, I4). Nothing
here changes how a task runs: bindings are slice 5 and the engine slice 3.
"""

from typing import Any

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException
from models import BacklogItem, Company, Sprint, User, WorkflowDefinition
from pydantic import Field
from schemas import RequestModel
from services.contracts import workflows
from services.loop import workflow_definitions as stored
from services.loop import workflow_view
from sqlmodel import Session

from routers.sod import owner_person

router = APIRouter(prefix="/v1", tags=["Workflows"])


class Definition(RequestModel):
    # The validator judges the rest; the backend sets ``version`` and the sha256.
    definition: dict[str, Any] = Field(
        json_schema_extra={
            "example": {
                "name": "acme.flow",
                "lifecycle": "work",
                "steps": [
                    {"key": "produce", "type": "produce", "after": []},
                    {"key": "verify", "type": "verify", "after": ["produce"]},
                ],
            }
        }
    )


def _refused(exc: stored.WorkflowRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _by(user: User | None) -> tuple[str, int | None]:
    return (getattr(user, "email", None) or "unknown", getattr(user, "id", None))


def _version(
    session: Session, user: User | None, workflow_id: int, role: str
) -> WorkflowDefinition:
    row = stored.by_id(session, workflow_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if role == "Owner":
        owner_person(session, user, row.company_id)
    else:
        require_company_role(session, user, row.company_id, role)
    return row


@router.get("/tasks/{task_id}/workflow")
async def task_workflow(
    task_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    item = session.get(BacklogItem, task_id)
    sprint = session.get(Sprint, item.sprint_id) if item is not None else None
    if item is None or sprint is None:
        raise HTTPException(status_code=404, detail="Task not found")
    require_company_role(session, user, sprint.company_id, "Viewer")
    return await workflow_view.task_workflow(session, item, sprint)


@router.get("/companies/{company_id}/workflows")
def company_workflows(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Viewer")
    if session.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return {
        "company_id": company_id,
        "versions": [
            stored.serialize(r, full=False) for r in stored.listing(session, company_id)
        ],
        "builtins": stored.builtins(),
        "step_types": workflows.registry(),
        "delivery_tests": stored.delivery_tests(),
        # No binding exists until slice 5: an active work version replaces
        # the built-in of its task kind (``workflow_engine``, slice 3).
        "bindings_read": False,
        "engine_runs": "active_by_kind",
    }


@router.post("/companies/{company_id}/workflows", status_code=201)
def draft_workflow(
    company_id: int,
    payload: Definition,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Manager")
    if session.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found")
    by, user_id = _by(user)
    try:
        row = stored.draft(
            session, company_id, payload.definition, by=by, user_id=user_id
        )
    except stored.WorkflowRefused as exc:
        raise _refused(exc) from exc
    return stored.serialize(row)


@router.get("/workflows/{workflow_id}")
def get_workflow(
    workflow_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    return stored.serialize(_version(session, user, workflow_id, "Viewer"))


@router.post("/workflows/{workflow_id}/validate")
def validate_workflow(
    workflow_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = _version(session, user, workflow_id, "Manager")
    return {"id": row.id, "status": row.status, **stored.check(row)}


@router.post("/workflows/{workflow_id}/revise", status_code=201)
def revise_workflow(
    workflow_id: int,
    payload: Definition,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = _version(session, user, workflow_id, "Manager")
    by, user_id = _by(user)
    try:
        new = stored.draft(
            session,
            row.company_id,
            payload.definition,
            by=by,
            user_id=user_id,
            revises=row,
        )
    except stored.WorkflowRefused as exc:
        raise _refused(exc) from exc
    return stored.serialize(new)


@router.post("/workflows/{workflow_id}/activate")
def activate_workflow(
    workflow_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = _version(session, user, workflow_id, "Owner")
    by, user_id = _by(user)
    try:
        return stored.serialize(stored.activate(session, row, by=by, user_id=user_id))
    except stored.WorkflowRefused as exc:
        raise _refused(exc) from exc


@router.post("/workflows/{workflow_id}/deactivate")
def deactivate_workflow(
    workflow_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = _version(session, user, workflow_id, "Owner")
    try:
        return stored.serialize(stored.deactivate(session, row, by=_by(user)[0]))
    except stored.WorkflowRefused as exc:
        raise _refused(exc) from exc


@router.post("/workflows/{workflow_id}/reject")
def reject_workflow(
    workflow_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = _version(session, user, workflow_id, "Owner")
    try:
        return stored.serialize(stored.reject(session, row, by=_by(user)[0]))
    except stored.WorkflowRefused as exc:
        raise _refused(exc) from exc
