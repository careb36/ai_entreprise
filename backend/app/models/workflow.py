"""A company's stored workflow definitions (``docs/WORKFLOWS.md`` §5, slice 2;
issue #829).

- ``WorkflowDefinition`` — one version of a named workflow: the graph as the
  validator would keep it, the sha256 the backend computed over it, who
  drafted it and the version it revises. A Manager drafts (``draft``); only
  a signed-in Owner activates one (``active``; the version of the same name
  it replaces becomes ``retired``), deactivates it (``retired``) or rejects a
  draft (``rejected``). A version is never edited: ``/revise`` opens the
  next. At most one version of a name is active per company (a partial
  unique index), and ``(company_id, name, version)`` is unique.

Nothing reads an active definition to run a task yet: bindings are slice 5
and the engine slice 3. The measurement columns of §3.6 come with slice 6.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel

ACTIVE_INDEX = "ux_workflow_definitions_active"


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class WorkflowDefinition(SQLModel, table=True):
    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint("company_id", "name", "version"),
        Index(
            ACTIVE_INDEX,
            "company_id",
            "name",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    name: str
    version: int
    # ``contracts/workflows.LIFECYCLES``: "work" | "after_done" | "sprint_close"
    lifecycle: str
    # "draft" | "active" | "retired" | "rejected"
    status: str = "draft"
    # The definition as the validator would keep it, with ``version`` set by
    # the backend; never edited once stored.
    graph: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    # ``contracts/workflows.definition_sha256(graph)``: computed here, never
    # read from the request (POSITIONING.md, rule 6).
    graph_sha256: str
    # The version this one revises (``/revise``), or None for a first version.
    supersedes_id: int | None = None
    created_by: str
    created_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(default_factory=_utcnow)
    activated_by: str | None = None
    activated_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    activated_at: datetime | None = None
    # Who ended it, and when: a deactivation, a newer activation that
    # replaced it, or a rejection of the draft.
    deactivated_by: str | None = None
    deactivated_at: datetime | None = None
