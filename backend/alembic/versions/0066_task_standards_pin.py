"""The company standards version a task is judged by:
``backlog_items.company_standard_set_id`` (issue #700, part 2;
``docs/archive/design/COMPANY_STANDARDS.md`` §3.2).

A task pins the set in force when it starts (its first prompt, else its
first delivery) and every re-attempt keeps it, so activating a new version
never changes the rule an unfinished task is judged by (as a workflow
version is pinned, WORKFLOWS §9). NULL for every existing task: none was
judged by a company set. A foreign key to ``company_standard_sets``, whose
rows are never deleted (a version ends as ``superseded``, ``reverted`` or
``rejected``).

Follows 0065 (correlation ids).

Revision ID: 0066
Revises: 0065
Create Date: 2026-12-01 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

_FK = "fk_backlog_items_company_standard_set_id"


def upgrade() -> None:
    with op.batch_alter_table("backlog_items", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("company_standard_set_id", sa.Integer(), nullable=True)
        )
        batch_op.create_foreign_key(
            _FK, "company_standard_sets", ["company_standard_set_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("backlog_items", schema=None) as batch_op:
        batch_op.drop_constraint(_FK, type_="foreignkey")
        batch_op.drop_column("company_standard_set_id")
