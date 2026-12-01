"""When a task settled its company standards: ``backlog_items.company_standards_pinned_at``
(issue #700, review of #790).

``company_standard_set_id`` (0066) alone cannot tell a task that started with
no set in force from one that has not started: both are NULL, so an Owner
activating a set between the first prompt and the delivery used to pin the
new set to a task already under way. The time the pin was settled is now
kept: with it and no set id, the task is judged by the catalogue alone for
the rest of its life. NULL for every existing task (not settled yet).

Revision ID: 0067
Revises: 0066
Create Date: 2026-12-01 18:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("backlog_items", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("company_standards_pinned_at", sa.DateTime(), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("backlog_items", schema=None) as batch_op:
        batch_op.drop_column("company_standards_pinned_at")
