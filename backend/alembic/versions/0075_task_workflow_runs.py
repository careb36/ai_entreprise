"""The workflow version a task runs, pinned when it starts (issue #829,
``docs/WORKFLOWS.md`` §3.5 and §7.3, slice 3): ``task_workflow_runs``.

One row per run of a stored definition: the definition's id, name and
version, the graph as it was and the sha256 the backend computed over it,
the ``claimed`` event that started the run, its state and why it could not
run. A built-in pins nothing, so a company with no active workflow writes
no row.

A new table only: nothing existing changes.

The revision id was chosen to be unique among open pull requests; it may be
renumbered and re-chained when it lands after another migration.

Revision ID: 0075_task_workflow_runs
Revises: 0073_audit_chain_checkpoints
Create Date: 2026-12-16 18:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0075_task_workflow_runs"
down_revision = "0073_audit_chain_checkpoints"
branch_labels = None
depends_on = None

TABLE = "task_workflow_runs"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column(
            "task_id", sa.Integer(), sa.ForeignKey("backlog_items.id"), nullable=False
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
        sa.Column("start_event_id", sa.Integer(), nullable=True),
        sa.Column("state", text(), nullable=False),
        sa.Column("reason", text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
    )
    op.create_index(f"ix_{TABLE}_company_id", TABLE, ["company_id"])
    op.create_index(f"ix_{TABLE}_task_id", TABLE, ["task_id"])


def downgrade() -> None:
    op.drop_index(f"ix_{TABLE}_task_id", table_name=TABLE)
    op.drop_index(f"ix_{TABLE}_company_id", table_name=TABLE)
    op.drop_table(TABLE)
