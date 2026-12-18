"""The forge's thread state on an imported review comment (issue #920).

``review_comments`` gains ``external_resolved`` (the thread was resolved on
the forge), ``external_outdated`` (the code it was written on has changed;
``line`` is then the line it was written on), ``external_anchor_commit`` (the
commit that line belongs to) and ``external_author_type`` (``bot`` or
``user``), as the workspace daemon read them with the person's ``gh`` or
``glab`` (``vscode-daemon/platform_reviews.py``).

Nullable columns only: nothing existing changes, and a comment imported
before, or from a daemon that does not send them, reads as it did.

The revision id was chosen to be unique among open pull requests; it may be
renumbered and re-chained when it lands after another migration.

Revision ID: 0080_review_thread_state
Revises: 0079_workflow_proposals
Create Date: 2026-12-18 20:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0080_review_thread_state"
down_revision = "0079_workflow_proposals"
branch_labels = None
depends_on = None

TABLE = "review_comments"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        batch_op.add_column(sa.Column("external_resolved", sa.Boolean(), nullable=True))
        batch_op.add_column(sa.Column("external_outdated", sa.Boolean(), nullable=True))
        batch_op.add_column(sa.Column("external_anchor_commit", text(), nullable=True))
        batch_op.add_column(sa.Column("external_author_type", text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        for column in (
            "external_author_type",
            "external_anchor_commit",
            "external_outdated",
            "external_resolved",
        ):
            batch_op.drop_column(column)
