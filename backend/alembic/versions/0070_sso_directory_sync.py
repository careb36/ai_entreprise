"""The directory group sync, off the sign-in path (issue #716):
``sso_directory_syncs``, ``sso_directory_sync_runs`` and
``sso_identities.directory_id``.

- ``sso_directory_syncs``: one per SSO connection (``ON DELETE CASCADE``): the
  Owner's configuration (provider, client id, the Fernet-encrypted secret, the
  Google key id and delegated admin) and the scheduler's state (last run,
  failures, backoff, cursor, a released removal guard).
- ``sso_directory_sync_runs``: one row per run, append-only, with its outcome,
  named reason and counts; no foreign key to the connection, so it outlives it.
- ``sso_identities.directory_id``: the directory's immutable id of the person,
  recorded at sign-in from the validated ID token (Entra ``oid``, Google
  ``sub``). Null until the person's next sign-in.

New tables and a nullable column only: nothing existing changes, and the sync
does nothing until an Owner stores a credential and enables it.

Numbered 0070 on top of #801's 0068, since #803 also adds a 0068 that will be
renumbered 0069; the chain is re-pointed when they land.

Revision ID: 0070
Revises: 0068
Create Date: 2026-12-01 22:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0070"
down_revision = "0068"
branch_labels = None
depends_on = None


def _company():
    return sa.Column(
        "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
    )


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    with op.batch_alter_table("sso_identities") as batch:
        batch.add_column(sa.Column("directory_id", text(), nullable=True))
    op.create_table(
        "sso_directory_syncs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        _company(),
        sa.Column(
            "connection_id",
            sa.Integer(),
            sa.ForeignKey("sso_connections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("client_id", text(), nullable=False),
        sa.Column("secret", text(), nullable=True),
        sa.Column("key_id", text(), nullable=True),
        sa.Column("subject", text(), nullable=True),
        sa.Column("created_by", text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("last_ok_at", sa.DateTime(), nullable=True),
        sa.Column("last_outcome", text(), nullable=True),
        sa.Column("last_reason", text(), nullable=True),
        sa.Column("failures", sa.Integer(), nullable=False),
        sa.Column("backoff_until", sa.DateTime(), nullable=True),
        sa.Column("cursor_user_id", sa.Integer(), nullable=False),
        sa.Column("guard_released_by", sa.Integer(), nullable=True),
        sa.Column("guard_released_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_sso_directory_syncs_company_id", "sso_directory_syncs", ["company_id"]
    )
    op.create_index(
        "ix_sso_directory_syncs_connection_id",
        "sso_directory_syncs",
        ["connection_id"],
        unique=True,
    )
    op.create_table(
        "sso_directory_sync_runs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        _company(),
        sa.Column("connection_id", sa.Integer(), nullable=False),
        sa.Column("provider", text(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("outcome", text(), nullable=False),
        sa.Column("reason", text(), nullable=False),
        *(
            sa.Column(name, sa.Integer(), nullable=False)
            for name in (
                "people_read",
                "people_applied",
                "people_unchanged",
                "people_skipped",
                "people_absent",
                "memberships_added",
                "memberships_removed",
                "removals_held",
                "requests",
            )
        ),
        sa.Column("retry_after_seconds", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_sso_directory_sync_runs_company_id",
        "sso_directory_sync_runs",
        ["company_id"],
    )
    op.create_index(
        "ix_sso_directory_sync_runs_connection_id",
        "sso_directory_sync_runs",
        ["connection_id"],
    )


def downgrade() -> None:
    op.drop_table("sso_directory_sync_runs")
    op.drop_table("sso_directory_syncs")
    with op.batch_alter_table("sso_identities") as batch:
        batch.drop_column("directory_id")
