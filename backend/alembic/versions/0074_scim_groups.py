"""SCIM 2.0 Groups (issue #717, second slice): ``scim_groups`` and
``scim_group_members``.

- ``scim_groups``: a group an SSO connection's provider pushed, with its
  opaque SCIM id, the provider's ``displayName`` (unique per connection) and
  ``externalId``, and the resource's write counter.
- ``scim_group_members``: who the provider says is in each group, by account.

Both are the provider's claims; they change teams only through the group
mapping. Both go with their connection (``ON DELETE CASCADE``), and members
with their group. New tables only: nothing existing changes, and nothing
happens until a provider pushes a group.

The revision id was chosen to be unique among open pull requests; it may be
renumbered when it lands after another migration.

Revision ID: 0074
Revises: 0070
Create Date: 2026-12-08 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0074"
down_revision = "0070"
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
        "scim_groups",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        _company(),
        _connection(),
        sa.Column("scim_id", text(), nullable=False),
        sa.Column("display_name", text(), nullable=False),
        sa.Column("external_id", text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("connection_id", "display_name"),
    )
    op.create_index("ix_scim_groups_company_id", "scim_groups", ["company_id"])
    op.create_index("ix_scim_groups_connection_id", "scim_groups", ["connection_id"])
    op.create_index("ix_scim_groups_scim_id", "scim_groups", ["scim_id"], unique=True)
    op.create_table(
        "scim_group_members",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        _company(),
        _connection(),
        sa.Column(
            "group_id",
            sa.Integer(),
            sa.ForeignKey("scim_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("group_id", "user_id"),
    )
    for column in ("company_id", "connection_id", "group_id", "user_id"):
        op.create_index(
            f"ix_scim_group_members_{column}", "scim_group_members", [column]
        )


def downgrade() -> None:
    op.drop_table("scim_group_members")
    op.drop_table("scim_groups")
