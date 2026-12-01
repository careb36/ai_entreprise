"""SCIM 2.0 provisioning, deprovisioning first (issue #717): ``scim_tokens``
and ``scim_users``.

- ``scim_tokens``: the bearer token of one SSO connection's provider, stored
  as sha256 only; at most one live per connection, enforced by the partial
  unique index ``ux_scim_tokens_live`` (``services/platform/scim_tokens.py``).
- ``scim_users``: the opaque SCIM id of a person through a connection, the
  provider's ``externalId``, the write counter, when SCIM deactivated the
  person (only then may SCIM reactivate them, and their SSO sign-in does not
  rejoin) and the tombstone a DELETE leaves.

Both go with their connection (``ON DELETE CASCADE``). New tables only:
nothing existing changes, and SCIM does nothing until an Owner issues a token.

Revision ID: 0068
Revises: 0067
Create Date: 2026-12-01 20:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def _company():
    return sa.Column(
        "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
    )


def _connection():
    return sa.Column(
        "connection_id",
        sa.Integer(),
        sa.ForeignKey("sso_connections.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        "scim_tokens",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        _company(),
        _connection(),
        sa.Column("token_hash", text(), nullable=False),
        sa.Column("created_by", text(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_reason", text(), nullable=True),
    )
    op.create_index("ix_scim_tokens_company_id", "scim_tokens", ["company_id"])
    op.create_index("ix_scim_tokens_connection_id", "scim_tokens", ["connection_id"])
    op.create_index(
        "ix_scim_tokens_token_hash", "scim_tokens", ["token_hash"], unique=True
    )
    op.create_index(
        "ux_scim_tokens_live",
        "scim_tokens",
        ["connection_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
        sqlite_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "scim_users",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        _company(),
        _connection(),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("scim_id", text(), nullable=False),
        sa.Column("external_id", text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("deactivated_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("connection_id", "user_id"),
    )
    op.create_index("ix_scim_users_company_id", "scim_users", ["company_id"])
    op.create_index("ix_scim_users_connection_id", "scim_users", ["connection_id"])
    op.create_index("ix_scim_users_user_id", "scim_users", ["user_id"])
    op.create_index("ix_scim_users_scim_id", "scim_users", ["scim_id"], unique=True)


def downgrade() -> None:
    op.drop_table("scim_users")
    op.drop_table("scim_tokens")
