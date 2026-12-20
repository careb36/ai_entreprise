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

- ``TaskWorkflowRun`` — the version a task runs, pinned when it starts
  (slice 3, ``services/loop/workflow_engine.py``): the definition's id, name,
  version, the graph as it was and the sha256 the backend computed over it,
  re-checked before every use. Written only for a stored definition: a
  built-in is code, the same for every task, and pins nothing, so a company
  with nothing active writes nothing new. ``state`` is ``running``, ``done``
  (closed on evidence) or ``refused`` (it could not run; the task was blocked
  for a person). The task's events stay the record of what happened; this
  row is what the task runs.

- ``BoardColumn`` — a custom board column (slice 4, ``services/loop/
  board_columns.py``): a label and a position over **exactly one** of the
  six task statuses, so a column is a view over a status (I11). A card's
  ``BacklogItem.board_column_id`` places it in one of its status's columns;
  nothing in the loop reads either. A Manager edits columns (§5).

- ``WorkflowBinding`` — a work workflow bound to a ``todo`` column, for
  one task kind or any (slice 5, ``services/loop/workflow_bindings.py``):
  the workflow's name, so the version in force is its active one. Only a
  signed-in Owner binds or unbinds (§9 decision 2). ``slot`` is the binding
  point the backend computes (column and kind), unique per company: one
  binding per point, NULLs included.

- ``ReleaseWorkflowRun`` — an after-done or sprint-close workflow's run
  (slice 8, ``services/loop/workflow_release.py`` pins it and
  ``services/release/workflow_runs.py`` runs it): the pinned version as for a
  task's, what started it (``trigger``, unique: the task's ``done`` event or
  the sprint's integration job) and each step's state and outcome
  (``steps``). Kept apart from ``TaskWorkflowRun``, which the history checker
  and the measurement read as the version a task worked under. Its outcomes
  are the platform's records (the integration, the publication, the
  delivery); a failure here never moves a task out of ``done``.

Since slice 6 (§3.6, ``services/loop/workflow_measure.py``) a work version
records, at its activation, the version it replaced (``replaced_id``) and the
numbers to beat (``baseline``); the platform measures it over the tasks
pinned to it (``measurement``) and records ``result``: ``kept``,
``reverted`` (its status becomes ``reverted`` and the version it replaced is
active again), ``flagged`` (worse, with nothing the platform may restore),
``unmeasured`` (too few tasks to judge) or ``restored`` (brought back by a
revert, and not measured again).

Since the second part of slice 6 (§3.6, ``services/loop/workflow_proposals.py``)
a draft the ScrumMaster proposed at a retrospective names its proposer
(``proposed_by``) and keeps the agent's reason (``proposal_claim``, a claim)
apart from the numbers the platform computed (``proposal_evidence``): a claim
and an observation never share a field. Only an Owner activates it.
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
    # "draft" | "active" | "retired" | "rejected" | "reverted"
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
    # Slice 6 (§3.6): the active version this one's activation retired, which
    # a revert brings back; None when it replaced the built-in.
    replaced_id: int | None = None
    # The numbers to beat, fixed at activation: the sprints and their numbers.
    baseline: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    # The numbers of the tasks pinned to this version, and the platform's result.
    measurement: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    # "kept" | "reverted" | "flagged" | "unmeasured" | "restored"
    result: str | None = None
    measured_at: datetime | None = None
    # Slice 6, proposals: who proposed this draft (``agent:ScrumMaster``), or
    # None for a person's draft; the agent's reason, a claim; and what the
    # platform recorded beside it (the sprint, its numbers), an observation.
    proposed_by: str | None = None
    proposal_claim: str | None = None
    proposal_evidence: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSON)
    )


class TaskWorkflowRun(SQLModel, table=True):
    __tablename__ = "task_workflow_runs"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    task_id: int = Field(foreign_key="backlog_items.id", index=True)
    definition_id: int = Field(foreign_key="workflow_definitions.id")
    name: str
    version: int
    # The graph the task runs, as the version held it when the run started.
    graph: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    # ``contracts/workflows.definition_sha256(graph)``, computed by the backend.
    graph_sha256: str
    # The task's ``claimed`` event that started the run: a ``done`` or
    # ``discarded`` event after it ends the pin.
    start_event_id: int | None = None
    # The binding it resolved from (slice 5), or None for an unbound version.
    binding_id: int | None = Field(default=None, foreign_key="workflow_bindings.id")
    # "running" | "done" | "refused"
    state: str = "running"
    # Why it could not run (``workflow_engine`` names the reason).
    reason: str | None = None
    started_at: datetime = Field(default_factory=_utcnow)
    ended_at: datetime | None = None


class BoardColumn(SQLModel, table=True):
    __tablename__ = "board_columns"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    # One of the six statuses (``services/tasks/board.VALID_STATUSES``);
    # fixed once created: a column of another status is another column.
    status: str
    label: str
    # Left to right among the custom columns of the same status.
    position: int = 0
    created_by: str
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


class WorkflowBinding(SQLModel, table=True):
    __tablename__ = "workflow_bindings"
    __table_args__ = (UniqueConstraint("company_id", "slot"),)

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    # "todo" until after-done and sprint-close workflows run (slice 8).
    point: str = "todo"
    # The custom column, or None for the status's own column.
    board_column_id: int | None = Field(default=None, foreign_key="board_columns.id")
    # The task kind it applies to, or None for any kind but QA's test-writing one.
    kind: str | None = None
    # The workflow's name: its active version is what runs.
    workflow_name: str
    # ``workflow_bindings.slot_of(point, column, kind)``, computed here.
    slot: str
    created_by: str
    created_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(default_factory=_utcnow)


class ReleaseWorkflowRun(SQLModel, table=True):
    __tablename__ = "release_workflow_runs"
    __table_args__ = (UniqueConstraint("trigger"),)

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    # ``contracts/workflows``: "after_done" | "sprint_close"
    lifecycle: str
    sprint_id: int = Field(foreign_key="sprints.id", index=True)
    # The task an after-done run is for; None for a sprint's.
    task_id: int | None = Field(default=None, foreign_key="backlog_items.id")
    definition_id: int = Field(foreign_key="workflow_definitions.id")
    name: str
    version: int
    graph: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    graph_sha256: str
    binding_id: int | None = Field(default=None, foreign_key="workflow_bindings.id")
    # What started it, computed by the backend: ``after_done:<task>:<event>``
    # or ``sprint_close:<sprint>:<integration>``. Unique, so two replicas
    # never start one run twice.
    trigger: str
    # The task's ``done`` event, or the sprint's integration job.
    trigger_event_id: int | None = None
    integration_id: int | None = None
    # "running" | "done" | "refused"
    state: str = "running"
    reason: str | None = None
    # One entry per step, in the plan's order: key, type, state ("pending",
    # "done"), outcome and what the platform recorded. Scheduling state, not
    # evidence: the records it names are.
    steps: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    # A replica advancing the run holds it until then (a conditional update).
    leased_until: datetime | None = None
    started_at: datetime = Field(default_factory=_utcnow)
    ended_at: datetime | None = None
