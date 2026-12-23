"""Workflows: a task's, read-only, and a company's stored definitions
(``docs/WORKFLOWS.md`` §5, slices 1 and 2; issue #829).

- ``GET  /v1/tasks/{id}/workflow``              the definition that applies to a task and where it stands (Viewer; ``loop/workflow_view.py``)
- ``GET  /v1/sprints/{id}/workflow``            the sprint workflow that applies at the close and the sprint's runs (Viewer; ``loop/workflow_release.py``)
- ``GET  /v1/companies/{id}/workflows``         the company's versions, the built-ins and the closed list of step types (Viewer)
- ``POST /v1/companies/{id}/workflows``         draft the first version of a new name (Manager)
- ``GET  /v1/workflows/{id}``                   one version with its graph and the validator's reading (Viewer)
- ``POST /v1/workflows/{id}/validate``          the validator on the stored version today; writes nothing (Manager)
- ``POST /v1/workflows/{id}/revise``            draft the next version of its name (Manager)
- ``POST /v1/workflows/{id}/activate``          put a version in force (a signed-in Owner; 409 while it is refused)
- ``POST /v1/workflows/{id}/deactivate``        retire the version in force (a signed-in Owner)
- ``POST /v1/workflows/{id}/reject``            close a draft (a signed-in Owner)
- ``GET  /v1/companies/{id}/workflow_bindings`` the company's bindings (Viewer)
- ``POST /v1/companies/{id}/workflow_bindings`` bind a work workflow to a todo column, an after-done one to the done point (for a kind or any) or a sprint one to the sprint's close (a signed-in Owner)
- ``DELETE /v1/workflow_bindings/{id}``         unbind (a signed-in Owner)

Activation, deactivation, rejection, binding and unbinding are a signed-in
human Owner's: an API token is refused like a Manager, and the Manager agent
never does them (``change_workflow`` is in ``ALWAYS_ESCALATE``; §9 decision
2, I4). The engine (slice 3) runs what they put in force, read through the
bindings since slice 5 (``loop/workflow_bindings.py``).
"""

from typing import Any

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException
from models import BacklogItem, Company, Sprint, User, WorkflowDefinition
from pydantic import Field
from schemas import RequestModel
from services.contracts import refusals, workflows
from services.loop import workflow_bindings as bindings
from services.loop import workflow_definitions as stored
from services.loop import workflow_release, workflow_view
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


class Binding(RequestModel):
    workflow_name: str = Field(min_length=1, max_length=64)
    # None: the todo status's own column.
    board_column_id: int | None = None
    # None: any kind but QA's test-writing one.
    kind: str | None = Field(default=None, max_length=32)
    point: str = Field(default="todo", max_length=16)


def _refused(exc: stored.WorkflowRefused | bindings.BindingRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _by(user: User | None) -> tuple[str, int | None]:
    return (getattr(user, "email", None) or "unknown", getattr(user, "id", None))


def _version(
    session: Session, user: User | None, workflow_id: int, role: str
) -> WorkflowDefinition:
    row = stored.by_id(session, workflow_id)
    if row is None:
        raise HTTPException(status_code=404, detail=refusals.say("workflow_not_found"))
    if role == "Owner":
        owner_person(session, user, row.company_id)
    else:
        require_company_role(session, user, row.company_id, role)
    return row


@router.get("/tasks/{task_id}/workflow")
def task_workflow(
    task_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    item = session.get(BacklogItem, task_id)
    sprint = session.get(Sprint, item.sprint_id) if item is not None else None
    if item is None or sprint is None:
        raise HTTPException(status_code=404, detail=refusals.say("task_not_found"))
    require_company_role(session, user, sprint.company_id, "Viewer")
    return workflow_view.task_workflow(session, item, sprint)


@router.get("/sprints/{sprint_id}/workflow")
def sprint_workflow(
    sprint_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    sprint = session.get(Sprint, sprint_id)
    if sprint is None:
        raise HTTPException(status_code=404, detail=refusals.say("sprint_not_found"))
    require_company_role(session, user, sprint.company_id, "Viewer")
    return workflow_release.sprint_view(session, sprint)


@router.get("/companies/{company_id}/workflows")
def company_workflows(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Viewer")
    if session.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
    return {
        "company_id": company_id,
        "versions": [
            stored.serialize(r, full=False) for r in stored.listing(session, company_id)
        ],
        "builtins": stored.builtins(),
        "step_types": workflows.registry(),
        "delivery_tests": stored.delivery_tests(),
        # Since slice 5 the engine reads bindings first, then an unbound
        # active work version by its task kind (``workflow_engine``).
        "bindings_read": True,
        "engine_runs": "bindings_then_active_by_kind",
        "bindings": [
            bindings.serialize(session, b)
            for b in bindings.listing(session, company_id)
        ],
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
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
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


@router.get("/companies/{company_id}/workflow_bindings")
def company_bindings(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Viewer")
    if session.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
    return {
        "company_id": company_id,
        "bindings": [
            bindings.serialize(session, b)
            for b in bindings.listing(session, company_id)
        ],
        "points": list(bindings.LIFECYCLE_OF),
        "later_points": [],
    }


@router.post("/companies/{company_id}/workflow_bindings", status_code=201)
def bind_workflow(
    company_id: int,
    payload: Binding,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    owner_person(session, user, company_id)
    if session.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
    by, user_id = _by(user)
    try:
        row = bindings.bind(
            session,
            company_id,
            workflow_name=payload.workflow_name,
            column_id=payload.board_column_id,
            kind=payload.kind,
            point=payload.point,
            by=by,
            user_id=user_id,
        )
    except bindings.BindingRefused as exc:
        raise _refused(exc) from exc
    return bindings.serialize(session, row)


@router.delete("/workflow_bindings/{binding_id}")
def unbind_workflow(
    binding_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = bindings.by_id(session, binding_id)
    if row is None:
        raise HTTPException(status_code=404, detail=refusals.say("binding_not_found"))
    owner_person(session, user, row.company_id)
    try:
        bindings.unbind(session, row, by=_by(user)[0])
    except bindings.BindingRefused as exc:
        raise _refused(exc) from exc
    return {"id": binding_id, "unbound": True}
