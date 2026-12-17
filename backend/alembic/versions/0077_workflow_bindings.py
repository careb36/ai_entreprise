"""Workflow bindings (issue #829, ``docs/WORKFLOWS.md`` §3.5, §5 and §7.5,
slice 5): ``workflow_bindings`` and ``task_workflow_runs.binding_id``.

A binding names a work workflow for a ``todo`` column (the status's own or
a custom one) and, optionally, a task kind. ``slot`` is the binding point
the backend computes, unique per company, so a NULL column or kind cannot
defeat the one-binding-per-point rule. A pin names the binding it resolved
from.

A new table and a nullable column: nothing existing changes, and a company
with no binding keeps slice 3's resolution.

The revision id was chosen to be unique among open pull requests; it may be
renumbered and re-chained when it lands after another migration.

Revision ID: 0077_workflow_bindings
Revises: 0076_board_columns
Create Date: 2026-12-17 18:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0077_workflow_bindings"
down_revision = "0076_board_columns"
branch_labels = None
depends_on = None

TABLE = "workflow_bindings"
_FK = "fk_task_workflow_runs_binding_id"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("point", text(), nullable=False),
        sa.Column(
            "board_column_id",
            sa.Integer(),
            sa.ForeignKey("board_columns.id"),
            nullable=True,
        ),
        sa.Column("kind", text(), nullable=True),
        sa.Column("workflow_name", text(), nullable=False),
        sa.Column("slot", text(), nullable=False),
        sa.Column("created_by", text(), nullable=False),
        sa.Column(
            "created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("company_id", "slot"),
    )
    op.create_index(f"ix_{TABLE}_company_id", TABLE, ["company_id"])
    with op.batch_alter_table("task_workflow_runs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("binding_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(_FK, TABLE, ["binding_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("task_workflow_runs", schema=None) as batch_op:
        batch_op.drop_constraint(_FK, type_="foreignkey")
        batch_op.drop_column("binding_id")
    op.drop_index(f"ix_{TABLE}_company_id", table_name=TABLE)
    op.drop_table(TABLE)
