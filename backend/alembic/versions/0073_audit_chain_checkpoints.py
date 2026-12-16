"""Chain checkpoints and several anchor authorities (issue #872;
``docs/archive/design/AUDIT_ANCHORS.md``).

- ``audit_chain_checkpoints``: where a company's live audit chain starts once
  the rows before it are archived, taken from an anchor a key the factory
  does not hold verified. Append-only; one per company and sequence number.
- ``audit_anchor_settings.tsa_authorities``: more RFC 3161 authorities beside
  ``tsa_url`` (a JSON list, empty by default).
- ``audit_anchor_settings.quorum``: how many distinct authorities must verify
  a head before it counts as verified (1, what was checked before).

A new table, a nullable column and an integer with a server default of 1:
nothing existing changes.

The revision id is unique on its own; it may be renumbered when merged after
another migration on 0072_workflow_definitions.

Revision ID: 0073_audit_chain_checkpoints
Revises: 0072_workflow_definitions
Create Date: 2026-12-16 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0073_audit_chain_checkpoints"
down_revision = "0072_workflow_definitions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        "audit_chain_checkpoints",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("chain_seq", sa.Integer(), nullable=False),
        sa.Column("chain_hash", text(), nullable=False),
        sa.Column(
            "anchor_id",
            sa.Integer(),
            sa.ForeignKey("audit_anchors.id"),
            nullable=False,
        ),
        sa.Column("authority", text(), nullable=False),
        sa.Column("verified_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_audit_chain_checkpoints_company_id",
        "audit_chain_checkpoints",
        ["company_id"],
    )
    op.create_index(
        "ux_audit_chain_checkpoints_company_seq",
        "audit_chain_checkpoints",
        ["company_id", "chain_seq"],
        unique=True,
    )
    with op.batch_alter_table("audit_anchor_settings") as batch:
        batch.add_column(sa.Column("tsa_authorities", sa.JSON(), nullable=True))
        batch.add_column(
            sa.Column("quorum", sa.Integer(), nullable=False, server_default="1")
        )


def downgrade() -> None:
    with op.batch_alter_table("audit_anchor_settings") as batch:
        batch.drop_column("quorum")
        batch.drop_column("tsa_authorities")
    op.drop_index(
        "ux_audit_chain_checkpoints_company_seq", table_name="audit_chain_checkpoints"
    )
    op.drop_index(
        "ix_audit_chain_checkpoints_company_id", table_name="audit_chain_checkpoints"
    )
    op.drop_table("audit_chain_checkpoints")
