"""Custom board columns, as views only (``docs/WORKFLOWS.md`` §3.5, §5 and
§6, slice 4; issue #829; ``services/loop/board_columns.py``).

- ``GET    /v1/companies/{id}/board_columns``  the company's columns in board order (Viewer)
- ``POST   /v1/companies/{id}/board_columns``  add a column over one status (Manager)
- ``PATCH  /v1/board_columns/{id}``            rename it, or move it among its status's columns (Manager)
- ``DELETE /v1/board_columns/{id}``            remove it; its cards return to their status's own column (Manager; 409 while a binding names it)
- ``POST   /v1/tasks/{id}/board_column``       place a card in one of its status's columns (Manager)

A column changes no status and a placement records no task event: a move to
another status is ``PATCH /v1/backlog/{id}``, as today (I11).
"""

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException
from models import BacklogItem, BoardColumn, Company, Sprint, User
from pydantic import Field
from schemas import RequestModel
from services.contracts import refusals
from services.loop import board_columns as columns
from sqlmodel import Session

router = APIRouter(prefix="/v1", tags=["Board columns"])


class NewColumn(RequestModel):
    status: str = Field(max_length=32, json_schema_extra={"example": "in_review"})
    label: str = Field(
        max_length=columns.LABEL_LIMIT * 2,
        json_schema_extra={"example": "Design review"},
    )


class ColumnChange(RequestModel):
    label: str | None = Field(default=None, max_length=columns.LABEL_LIMIT * 2)
    # The index among the custom columns of the same status, from 0.
    position: int | None = Field(default=None, ge=0, le=columns.MAX_COLUMNS)


class Placement(RequestModel):
    # None: the card's status's own column.
    board_column_id: int | None = None


def _refused(exc: columns.ColumnRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


def _by(user: User | None) -> str:
    return getattr(user, "email", None) or "unknown"


def _column(session: Session, user: User | None, column_id: int) -> BoardColumn:
    row = columns.by_id(session, column_id)
    if row is None:
        raise HTTPException(status_code=404, detail=refusals.say("column_not_found"))
    require_company_role(session, user, row.company_id, "Manager")
    return row


@router.get("/companies/{company_id}/board_columns")
def list_board_columns(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Viewer")
    return {
        "columns": [
            columns.serialize(c) for c in columns.of_company(session, company_id)
        ],
        "statuses": list(columns.STATUSES),
        "max_columns": columns.MAX_COLUMNS,
        "label_limit": columns.LABEL_LIMIT,
    }


@router.post("/companies/{company_id}/board_columns", status_code=201)
def add_board_column(
    company_id: int,
    payload: NewColumn,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Manager")
    if session.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail=refusals.say("company_not_found"))
    try:
        row = columns.create(
            session, company_id, payload.status, payload.label, by=_by(user)
        )
    except columns.ColumnRefused as exc:
        raise _refused(exc) from exc
    return columns.serialize(row)


@router.patch("/board_columns/{column_id}")
def change_board_column(
    column_id: int,
    payload: ColumnChange,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = _column(session, user, column_id)
    try:
        row = columns.change(
            session, row, by=_by(user), label=payload.label, position=payload.position
        )
    except columns.ColumnRefused as exc:
        raise _refused(exc) from exc
    return columns.serialize(row)


@router.delete("/board_columns/{column_id}")
def remove_board_column(
    column_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    row = _column(session, user, column_id)
    removed = row.id
    try:
        returned = columns.remove(session, row, by=_by(user))
    except columns.ColumnRefused as exc:
        raise _refused(exc) from exc
    return {"id": removed, "cards_returned": returned}


@router.post("/tasks/{task_id}/board_column")
def place_on_board_column(
    task_id: int,
    payload: Placement,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    item = session.get(BacklogItem, task_id)
    sprint = session.get(Sprint, item.sprint_id) if item else None
    if item is None or sprint is None:
        raise HTTPException(status_code=404, detail=refusals.say("task_not_found"))
    require_company_role(session, user, sprint.company_id, "Manager")
    try:
        return columns.place(session, item, sprint.company_id, payload.board_column_id)
    except columns.ColumnRefused as exc:
        raise _refused(exc) from exc
