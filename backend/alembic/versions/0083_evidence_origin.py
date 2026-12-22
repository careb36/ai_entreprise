"""Who observed a verification's evidence: ``verifications.evidence_origin``
(issue #957).

The platform, or the caller of ``POST /v1/agent_runs/{id}/verify`` by kind and
id, computed by the backend (``services/evidence/evidence_origin.py``). NULL
for every existing row: its origin was not recorded, and is shown as unknown,
never filled in. No verdict is rewritten.

The revision id is this change's own; it may be renumbered at merge if
another migration lands first.

Revision ID: 0083_evidence_origin
Revises: 0082_release_workflow_runs
Create Date: 2026-12-22 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0083_evidence_origin"
down_revision = "0082_release_workflow_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("verifications", schema=None) as batch_op:
        batch_op.add_column(sa.Column("evidence_origin", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("verifications", schema=None) as batch_op:
        batch_op.drop_column("evidence_origin")
