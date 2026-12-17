"""Custom board columns, as views only (issue #829, ``docs/WORKFLOWS.md``
§3.5, §5 and §7.4, slice 4): ``board_columns`` and
``backlog_items.board_column_id``.

A custom column is a label and a position over exactly one of the six task
statuses; a card's ``board_column_id`` places it in one of its status's
columns. Nothing in the loop reads either (I11).

A new table and a nullable column: nothing existing changes, and a company
with no column keeps today's board.

The revision id was chosen to be unique among open pull requests; it may be
renumbered and re-chained when it lands after another migration.

Revision ID: 0076_board_columns
Revises: 0075_task_workflow_runs
Create Date: 2026-12-17 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0076_board_columns"
down_revision = "0075_task_workflow_runs"
branch_labels = None
depends_on = None

TABLE = "board_columns"
_FK = "fk_backlog_items_board_column_id"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("status", text(), nullable=False),
        sa.Column("label", text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_by", text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index(f"ix_{TABLE}_company_id", TABLE, ["company_id"])
    with op.batch_alter_table("backlog_items", schema=None) as batch_op:
        batch_op.add_column(sa.Column("board_column_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(_FK, TABLE, ["board_column_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("backlog_items", schema=None) as batch_op:
        batch_op.drop_constraint(_FK, type_="foreignkey")
        batch_op.drop_column("board_column_id")
    op.drop_index(f"ix_{TABLE}_company_id", table_name=TABLE)
    op.drop_table(TABLE)
