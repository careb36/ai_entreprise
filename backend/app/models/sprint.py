"""
SQLModel ORM models for sprint management and the transactional outbox.

Tables:
- ``Sprint``       — a time-boxed iteration for a company.
- ``BacklogItem``  — a single task on the sprint board (Kanban card).
- ``OutboxEvent``  — transactional outbox rows published to NATS by the background worker.
"""

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, Text, Uuid
from sqlalchemy.ext.mutable import MutableList
from sqlmodel import Column, Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _new_correlation_id() -> UUID:
    return uuid4()


class CommentList(MutableList):
    """
    A JSON list whose in-place changes are persisted.

    Workers append to ``item.comments`` and assign the same list back; a plain
    ``JSON`` column does not see that change, so every comment after the first
    was silently dropped.  Legacy rows that stored the list as a JSON string
    are read as a list.
    """

    @classmethod
    def coerce(cls, key: str, value: Any) -> Any:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = []
            if not isinstance(value, list):
                value = []
        return super().coerce(key, value)


class Sprint(SQLModel, table=True):
    """A scope-bounded work iteration owned by a company."""

    __tablename__ = "sprints"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id")
    business_unit_id: int | None = Field(default=None, foreign_key="business_units.id")
    sprint_name: str
    start_date: str | None = None  # ISO-8601 date string
    scope_size: str = "M"  # "S" (≤4 items) | "M" (≤8) | "L" (≤12)
    duration_days: int | None = None  # deprecated — kept for backwards compat
    # "planned" | "active" | "paused" | "completed" | "cancelled" | "needs_split"
    # (``services/loop/sprint_control.py`` says which of them let agents work).
    status: str = "active"
    goal: str | None = None  # Sprint goal statement for the team
    # The objective the person wrote, whole and as written (migration 0056):
    # input, never cut, and apart from ``goal``, which the planner's model may
    # write. Empty for a sprint started without a prompt.
    objective: str | None = Field(default=None, sa_column=Column(Text))
    # Why the sprint is paused, when the worker paused it (e.g. no credit).
    pause_reason: str | None = None
    # The reason's code (``contracts/text_codes.fields``), written and cleared
    # with it (migration 0086); empty for a reason with no code.
    pause_code: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSON(none_as_null=True))
    )
    # The approved specification this sprint was planned from, if any.
    specification_id: int | None = Field(default=None, foreign_key="specifications.id")
    # Archived by its Owner (``services/loop/sprint_archive.py``): a halted sprint
    # with recorded work leaves the lists, the inbox and carry-over, and its
    # board, runs, events and audit rows stay readable by id. Empty: listed.
    archived_at: datetime | None = None
    archived_by: str | None = None
    archive_reason: str | None = None
    # The roles this sprint's tasks may go to (``services/planning/sprint_team.py``):
    # the PO suggests them, a Manager confirms. Empty: every role the company
    # hired, as before.
    team: Any | None = Field(default=None, sa_column=Column(JSON))
    # Who chose it: "suggested", "person", "automatic" or "all" (no team).
    team_source: str | None = None
    # The signed-in account that started it (``POST /v1/start_sprint``),
    # taken from the session, never the request body; empty for a sprint the
    # platform opened (carry-over, the next sprint) or one from before
    # migration 0029. The usage report attributes the sprint's work by it.
    started_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    # A Manager's bypass of the company's run window (issue #736,
    # services/loop/run_window_gate.py): its tasks start at once. Audited.
    urgent: bool = False
    # Set while the run window holds some of its work back: when the backend
    # computed the window opens (UTC). The release worker reads it.
    run_window_wait_until: datetime | None = None


class BacklogItem(SQLModel, table=True):
    """
    A single task / user story on the sprint board.

    ``status`` drives the Kanban column placement.
    ``comments`` stores a JSON list of ``{author, text, created_at}`` objects
    appended by agents and human reviewers over the item's lifecycle.
    """

    __tablename__ = "backlog_items"

    id: int | None = Field(default=None, primary_key=True)
    sprint_id: int = Field(foreign_key="sprints.id")
    title: str
    description: str = ""
    status: str = "todo"  # "todo" | "in_progress" | "in_review" | "done" | "blocked"
    priority: str = "medium"  # "low" | "medium" | "high" | "critical"
    assignee: str | None = None  # Agent role or human name
    comments: Any | None = Field(
        default=None, sa_column=Column(CommentList.as_mutable(JSON))
    )
    # The specification's criteria ids this task covers (``REQ-1.2``), when
    # the sprint was planned from one; ``services.planning.spec_planning`` reads them.
    covers: Any | None = Field(default=None, sa_column=Column(JSON))
    # Ids of tasks in the same sprint that must be done first
    # (``services.tasks.dependencies``); the worker waits for them.
    depends_on: Any | None = Field(default=None, sa_column=Column(JSON))
    # ``acceptance_tests`` for the QA task that writes the acceptance tests of a
    # requirement before its implementation (``services.evidence.acceptance``); else None.
    kind: str | None = None
    # The company standards set version this task is judged by, pinned when
    # it starts and kept by every re-attempt (issue #700,
    # ``services/loop/company_standards_delivery.py``); None: none in force then.
    company_standard_set_id: int | None = Field(
        default=None, foreign_key="company_standard_sets.id"
    )
    # When the pin was settled: set with no set id, the task started with none
    # in force and stays judged by the catalogue alone (migration 0067).
    company_standards_pinned_at: datetime | None = None
    # The custom column the card sits in (``BoardColumn``, issue #829 slice
    # 4): a view over ``status``, only ever one of its status's columns.
    # A status change clears it (``services/tasks/task_events.record``); the
    # loop never reads it (docs/WORKFLOWS.md I11).
    board_column_id: int | None = Field(default=None, foreign_key="board_columns.id")
    created_at: datetime | None = Field(default_factory=_utcnow)
    updated_at: datetime | None = Field(default_factory=_utcnow)


class OutboxEvent(SQLModel, table=True):
    """
    Transactional outbox entry for reliable NATS message delivery.

    The ``process_outbox`` background worker polls this table for pending
    rows, publishes them to NATS, and marks them completed.  Rows that
    exceed 5 retries are marked ``"failed"`` and require manual inspection.

    Using ``FOR UPDATE SKIP LOCKED`` in the worker query prevents duplicate
    processing when multiple worker replicas run concurrently (e.g. in K8s).

    ``correlation_id`` is generated once when the row is created and never
    rewritten by the worker. It is the stable id carried from publish through
    JetStream consume, daemon call, verification and AgentRun, distinct from
    ``Nats-Msg-Id``, which remains for dedup only.
    """

    __tablename__ = "outbox_events"

    id: int | None = Field(default=None, primary_key=True)
    aggregate_type: str  # Domain entity type (e.g. "backlog_item", "sprint")
    aggregate_id: str  # PK of the domain entity that triggered this event
    event_type: str  # Action that produced the event (e.g. "nats_publish")
    payload: Any | None = Field(
        default=None, sa_column=Column(JSON)
    )  # {"subject": "...", "message": {...}}
    status: str = "pending"  # "pending" | "completed" | "failed"
    retry_count: int = 0  # Incremented on each failed delivery attempt
    created_at: datetime | None = Field(default_factory=_utcnow)
    processed_at: datetime | None = (
        None  # Set when status transitions to completed/failed
    )
    # Stable id for end-to-end tracing of this async run; nullable for legacy
    # rows and backfilled once by migration when NULL.
    correlation_id: UUID | None = Field(
        default=None,
        sa_column=Column(Uuid(), index=True),
    )

    def ensure_correlation_id(self) -> UUID:
        """Return the stable id, generating it exactly once.

        Generation happens only for rows that predate a migration or an
        enqueue path not using ``correlation_id``; a caller that already
        assigned one gets it back unchanged so a retry can never rotate it.
        """
        if self.correlation_id is None:
            self.correlation_id = uuid4()
        return self.correlation_id
