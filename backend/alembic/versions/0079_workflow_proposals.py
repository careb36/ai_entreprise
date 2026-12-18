"""Workflow proposals (issue #829, ``docs/WORKFLOWS.md`` §3.6 and §7.9,
slice 6, second part): the ScrumMaster's proposed versions name their
proposer.

``workflow_definitions`` gains ``proposed_by`` (``agent:ScrumMaster`` for a
draft proposed at a retrospective, None for a person's draft),
``proposal_claim`` (the agent's reason, a claim) and ``proposal_evidence``
(the sprint and the numbers the platform computed, an observation). A claim
and an observation never share a column.

Nullable columns only: nothing existing changes, and every earlier draft
reads as a person's.

The revision id was chosen to be unique among open pull requests; it may be
renumbered and re-chained when it lands after another migration.

Revision ID: 0079_workflow_proposals
Revises: 0078_workflow_measurement
Create Date: 2026-12-18 18:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0079_workflow_proposals"
down_revision = "0078_workflow_measurement"
branch_labels = None
depends_on = None

TABLE = "workflow_definitions"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        batch_op.add_column(sa.Column("proposed_by", text(), nullable=True))
        batch_op.add_column(sa.Column("proposal_claim", text(), nullable=True))
        batch_op.add_column(sa.Column("proposal_evidence", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table(TABLE, schema=None) as batch_op:
        for column in ("proposal_evidence", "proposal_claim", "proposed_by"):
            batch_op.drop_column(column)
