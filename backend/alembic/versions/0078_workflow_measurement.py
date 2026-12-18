"""Workflow measurement (issue #829, ``docs/WORKFLOWS.md`` §3.6, §5 and
§7.8, slice 6): the numbers a work version is judged on and what the
platform decided.

``workflow_definitions`` gains ``replaced_id`` (the version an activation
retired, which a revert brings back), ``baseline`` (the numbers to beat,
recorded at activation), ``measurement`` and ``result`` (``kept``,
``reverted``, ``unmeasured``, ``flagged`` or ``restored``) with
``measured_at``. A reverted version's ``status`` is ``reverted``; the
column is plain text, so no constraint changes.

Nullable columns only: nothing existing changes, and a version activated
before this migration has no baseline and is never measured.

The revision id was chosen to be unique among open pull requests; it may be
renumbered and re-chained when it lands after another migration.

Revision ID: 0078_workflow_measurement
Revises: 0077_workflow_bindings
Create Date: 2026-12-18 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0078_workflow_measurement"
down_revision = "0077_workflow_bindings"
branch_labels = None
depends_on = None

TABLE = "workflow_definitions"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        batch_op.add_column(sa.Column("replaced_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("baseline", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("measurement", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("result", text(), nullable=True))
        batch_op.add_column(sa.Column("measured_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        for column in (
            "measured_at",
            "result",
            "measurement",
            "baseline",
            "replaced_id",
        ):
            batch_op.drop_column(column)
