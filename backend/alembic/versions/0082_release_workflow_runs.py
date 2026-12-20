"""After-done and sprint-close workflow runs (issue #829, ``docs/WORKFLOWS.md``
§3.5, §5 and §7.11, slice 8): ``release_workflow_runs``.

One row per run of an after-done workflow (a task closed ``done`` under a
binding of the ``done`` column) or of a sprint workflow (a sprint closed
under a binding of the sprint's close): the pinned version, what started it
(``trigger``, unique, so two replicas never start one run twice) and each
step's state and outcome. Kept apart from ``task_workflow_runs``, which the
history checker and the measurement read as the version a task worked under.

A new table: nothing existing changes, and a company with no binding of a
``done`` column or of the sprint's close writes nothing here.

The revision id is this change's own; it may be renumbered and re-chained at
merge if another migration lands first.

Revision ID: 0082_release_workflow_runs
Revises: 0081_mcp_read_only_tools
Create Date: 2026-12-20 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0082_release_workflow_runs"
down_revision = "0081_mcp_read_only_tools"
branch_labels = None
depends_on = None

TABLE = "release_workflow_runs"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("lifecycle", text(), nullable=False),
        sa.Column(
            "sprint_id", sa.Integer(), sa.ForeignKey("sprints.id"), nullable=False
        ),
        sa.Column(
            "task_id", sa.Integer(), sa.ForeignKey("backlog_items.id"), nullable=True
        ),
        sa.Column(
            "definition_id",
            sa.Integer(),
            sa.ForeignKey("workflow_definitions.id"),
            nullable=False,
        ),
        sa.Column("name", text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("graph", sa.JSON(), nullable=True),
        sa.Column("graph_sha256", text(), nullable=False),
        sa.Column(
            "binding_id",
            sa.Integer(),
            sa.ForeignKey("workflow_bindings.id"),
            nullable=True,
        ),
        sa.Column("trigger", text(), nullable=False),
        sa.Column("trigger_event_id", sa.Integer(), nullable=True),
        sa.Column("integration_id", sa.Integer(), nullable=True),
        sa.Column("state", text(), nullable=False),
        sa.Column("reason", text(), nullable=True),
        sa.Column("steps", sa.JSON(), nullable=True),
        sa.Column("leased_until", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("trigger"),
    )
    op.create_index(f"ix_{TABLE}_company_id", TABLE, ["company_id"])
    op.create_index(f"ix_{TABLE}_sprint_id", TABLE, ["sprint_id"])


def downgrade() -> None:
    op.drop_index(f"ix_{TABLE}_sprint_id", table_name=TABLE)
    op.drop_index(f"ix_{TABLE}_company_id", table_name=TABLE)
    op.drop_table(TABLE)
