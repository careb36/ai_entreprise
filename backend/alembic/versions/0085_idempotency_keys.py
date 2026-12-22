"""The first result of a creation, kept by its ``Idempotency-Key``.

``idempotency_keys`` holds, per caller, endpoint and key, the sha256 of the
request and the result it got, written in the same transaction as the work
(``services/platform/idempotency.py``). The unique constraint is what makes a
key work once. No existing row changes. Downgrading drops the stored results:
a request repeated after that is treated as new.

The revision id is this change's own; it may be renumbered and re-chained at
merge if another migration lands first.

Revision ID: 0085_idempotency_keys
Revises: 0084_github_binding_per_company
Create Date: 2026-12-22 18:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0085_idempotency_keys"
down_revision = "0084_github_binding_per_company"
branch_labels = None
depends_on = None

TABLE = "idempotency_keys"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("caller", sa.Integer(), nullable=False),
        sa.Column("endpoint", text(), nullable=False),
        sa.Column("key_hash", text(), nullable=False),
        sa.Column("request_hash", text(), nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "caller", "endpoint", "key_hash", name="uq_idempotency_keys_scope"
        ),
    )
    op.create_index(f"ix_{TABLE}_created_at", TABLE, ["created_at"])


def downgrade() -> None:
    op.drop_index(f"ix_{TABLE}_created_at", table_name=TABLE)
    op.drop_table(TABLE)
