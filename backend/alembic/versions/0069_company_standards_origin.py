"""Where a company standards draft came from, the revert it proposes, and the
company's ``unverifiable`` tolerance (issue #700, part 3;
``docs/archive/design/COMPANY_STANDARDS.md`` §8, §12 decisions 2, 6 and 9).

``company_standard_sets`` gains:

- ``origin``: ``import`` (a Manager read the repository's file), ``agent``
  (the ScrumMaster proposed a standard at a retrospective), ``revert`` (the
  platform prepared the revert of a flagged version) or ``every_delivery``
  (the company's every-delivery commands written as command standards).
  Every existing row is an ``import``.
- ``origin_evidence``: what the platform recorded when it wrote the draft
  (the retrospective's numbers, the measurement of the flagged version, the
  migrated commands). An observation.
- ``origin_claim``: the agent's own words for why it proposed the standard.
  A claim, kept apart from the evidence (rule 1).
- ``reverts_id``: the flagged version a revert draft undoes.
- ``flagged_at``: when the numbers flagged this version to the Owners.

``companies`` gains ``standards_unverifiable_tolerance``: NULL means the
default (0.20), set by a signed-in Owner.

No existing row changes meaning.

Follows 0068 (SCIM provisioning, #801); renumbered from 0068.

Revision ID: 0069
Revises: 0068
Create Date: 2026-12-01 21:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    with op.batch_alter_table("company_standard_sets", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("origin", text(), nullable=False, server_default="import")
        )
        batch_op.add_column(sa.Column("origin_evidence", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("origin_claim", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("reverts_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("flagged_at", sa.DateTime(), nullable=True))
    with op.batch_alter_table("companies", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("standards_unverifiable_tolerance", sa.Float(), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("companies", schema=None) as batch_op:
        batch_op.drop_column("standards_unverifiable_tolerance")
    with op.batch_alter_table("company_standard_sets", schema=None) as batch_op:
        batch_op.drop_column("flagged_at")
        batch_op.drop_column("reverts_id")
        batch_op.drop_column("origin_claim")
        batch_op.drop_column("origin_evidence")
        batch_op.drop_column("origin")
