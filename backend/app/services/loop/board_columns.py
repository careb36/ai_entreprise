"""Custom board columns, as views only (``docs/WORKFLOWS.md`` §3.5, §5, §6
and I11, slice 4; issue #829).

A company may add columns such as "Design review". Each maps to **exactly
one** of the six task statuses and is a view over it:

- The board shows the six statuses left to right, as today. A status's own
  column comes first, then its custom columns in their order. A card sits in
  its status's own column unless ``BacklogItem.board_column_id`` places it in
  one of that status's custom columns; a placement naming another status's
  column is read as none.
- ``place`` moves a card between two columns of one status. It changes no
  status, records no task event and leaves ``updated_at`` alone: the write is
  a conditional update on the card's status, so it never lands on a card
  whose status changed meanwhile. A move to another status's column is
  today's status move (``PATCH /v1/backlog/{id}``), with its rules; the
  task's event writer clears the placement on every status change
  (``services/tasks/task_events.record``).
- Task events, the history checker, dependencies, the inbox, sprint closing
  and the task worker read only ``BacklogItem.status``; nothing in the loop
  reads a column (I11).
- ``board_view`` adds the columns and the placements to the board's answer
  only when the company has a column, so a company with none gets today's
  board, byte for byte.

Who may: any member reads the columns (Viewer); a Manager adds, renames,
reorders and removes them and places cards, as a Manager moves cards today
(§5: "a Manager drafts, validates and edits custom columns"). A column's
status is fixed once created. Each change to a column is audited
(``board_column_added``, ``board_column_changed``, ``board_column_removed``)
in the transaction of the change; a placement is a view and is not.

Since slice 5 a binding may name a ``todo`` column
(``workflow_bindings``); such a column cannot be removed until an Owner
unbinds it. Removing any other column clears its placements.

Taken from Aixle Flow (Apache 2.0), read as data only: columns as a
company's own ordered list, each a view over a fixed state.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from models import BacklogItem, BoardColumn
from sqlalchemy import update
from sqlmodel import Session, select

from services.contracts import refusals
from services.loop import workflow_bindings
from services.platform.agent_service import AgentService

# The board's statuses, left to right (frontend ``lib/kanban.BOARD_COLUMNS``).
STATUSES = ("todo", "in_progress", "in_review", "done", "blocked", "discarded")
LABEL_LIMIT = 60
# Per company: enough for any board a person reads, bounded all the same
# (OWASP API Security Top 10 2023, API4 unrestricted resource consumption).
MAX_COLUMNS = 24
TOKEN = "api-token:"


class ColumnRefused(ValueError):
    def __init__(self, status: int, reason: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = refusals.body(detail, reason=reason, detail=detail)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _label(value: str) -> str:
    label = " ".join((value or "").split())
    if not label:
        raise ColumnRefused(422, "label_empty", refusals.say("column_label_empty"))
    if len(label) > LABEL_LIMIT:
        raise ColumnRefused(
            422,
            "label_too_long",
            refusals.say("column_label_too_long", limit=LABEL_LIMIT),
        )
    return label


def _audit(session: Session, column: BoardColumn, by: str, action: str, **result):
    AgentService().audit_interaction(
        session=session,
        company_id=column.company_id,
        interaction_id=f"company:{column.company_id}:board_columns",
        # An API token acts as ``api-token:<id>``; a person as ``human:<email>``.
        agent_id=by if by.startswith(TOKEN) else f"human:{by}",
        action=action,
        details={"company_id": str(column.company_id), "column_id": column.id},
        result={"status": column.status, "label": column.label, **result},
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def serialize(column: BoardColumn) -> dict[str, Any]:
    return {
        "id": column.id,
        "company_id": column.company_id,
        "status": column.status,
        "label": column.label,
        "position": column.position,
    }


def of_company(session: Session, company_id: int) -> list[BoardColumn]:
    """The company's columns in board order: by status, then position."""
    rows = session.exec(
        select(BoardColumn).where(BoardColumn.company_id == company_id)
    ).all()
    return sorted(rows, key=lambda c: (STATUSES.index(c.status), c.position, c.id or 0))


def by_id(session: Session, column_id: int) -> BoardColumn | None:
    return session.get(BoardColumn, column_id)


def _siblings(session: Session, company_id: int, status: str) -> list[BoardColumn]:
    return [c for c in of_company(session, company_id) if c.status == status]


def _renumber(session: Session, columns: list[BoardColumn]) -> None:
    for index, column in enumerate(columns):
        if column.position != index:
            column.position = index
            session.add(column)


def create(
    session: Session, company_id: int, status: str, label: str, *, by: str
) -> BoardColumn:
    if status not in STATUSES:
        raise ColumnRefused(
            422, "unknown_status", f"A column maps to one of {list(STATUSES)}"
        )
    text = _label(label)
    if len(of_company(session, company_id)) >= MAX_COLUMNS:
        raise ColumnRefused(
            409, "too_many_columns", refusals.say("column_limit", limit=MAX_COLUMNS)
        )
    column = BoardColumn(
        company_id=company_id,
        status=status,
        label=text,
        position=len(_siblings(session, company_id, status)),
        created_by=by,
    )
    session.add(column)
    session.flush()
    _audit(session, column, by, "board_column_added")
    session.commit()
    session.refresh(column)
    return column


def change(
    session: Session,
    column: BoardColumn,
    *,
    by: str,
    label: str | None = None,
    position: int | None = None,
) -> BoardColumn:
    """Rename *column*, or move it to *position* among its status's columns."""
    before = {"label": column.label, "position": column.position}
    if label is not None:
        column.label = _label(label)
    if position is not None:
        others = [
            c
            for c in _siblings(session, column.company_id, column.status)
            if c.id != column.id
        ]
        others.insert(max(0, min(position, len(others))), column)
        _renumber(session, others)
    column.updated_at = _now()
    session.add(column)
    session.flush()
    _audit(session, column, by, "board_column_changed", before=before)
    session.commit()
    session.refresh(column)
    return column


def remove(session: Session, column: BoardColumn, *, by: str) -> int:
    """Remove *column*; its cards return to their status's own column. A
    column a binding names is a 409 ``column_bound`` until it is unbound
    (§3.5, slice 5)."""
    bound = workflow_bindings.naming_column(session, column.id)
    if bound:
        raise ColumnRefused(
            409,
            "column_bound",
            refusals.say(
                "column_bound", names=sorted({b.workflow_name for b in bound})
            ),
        )
    cleared = session.exec(
        update(BacklogItem)
        .where(BacklogItem.board_column_id == column.id)
        .values(board_column_id=None)
    ).rowcount
    _audit(session, column, by, "board_column_removed", cards_returned=cleared)
    status, company_id = column.status, column.company_id
    session.delete(column)
    session.flush()
    _renumber(session, _siblings(session, company_id, status))
    session.commit()
    return cleared


def place(
    session: Session, item: BacklogItem, company_id: int, column_id: int | None
) -> dict[str, Any]:
    """Put *item* in one of its status's columns (None: the status's own).

    No status change, no task event, no ``updated_at``: a conditional update
    on the status the card has, so a card whose status changed meanwhile is
    refused, never placed in a column of another status.
    """
    if column_id is not None:
        column = by_id(session, column_id)
        if column is None or column.company_id != company_id:
            raise ColumnRefused(
                404, "column_not_found", refusals.say("column_not_found")
            )
        if column.status != item.status:
            raise ColumnRefused(
                409,
                "status_mismatch",
                refusals.say("column_status_mismatch"),
            )
    placed = session.exec(
        update(BacklogItem)
        .where(BacklogItem.id == item.id, BacklogItem.status == item.status)
        .values(board_column_id=column_id)
        .execution_options(synchronize_session=False)
    ).rowcount
    if placed != 1:
        session.rollback()
        raise ColumnRefused(
            409, "status_changed", refusals.say("column_status_changed")
        )
    session.commit()
    return {"id": item.id, "status": item.status, "board_column_id": column_id}


def board_view(
    session: Session, company_id: int, items: list[BacklogItem]
) -> dict[str, Any]:
    """The columns and placements a board adds; nothing with no column."""
    columns = of_company(session, company_id)
    if not columns:
        return {}
    status_of = {c.id: c.status for c in columns}
    return {
        "board_columns": [serialize(c) for c in columns],
        # Only placements that match the card's status (a view of it).
        "placements": {
            str(i.id): i.board_column_id
            for i in items
            if i.board_column_id is not None
            and status_of.get(i.board_column_id) == i.status
        },
    }
