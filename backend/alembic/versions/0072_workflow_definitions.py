"""A company's stored workflow definitions (issue #829, ``docs/WORKFLOWS.md``
§5, slice 2): ``workflow_definitions``.

One row per version of a named workflow: the graph as the validator would
keep it, the sha256 the backend computed over it, who drafted, activated
and deactivated it, and the version it revises. ``(company_id, name,
version)`` is unique, and a partial unique index keeps at most one active
version of a name per company.

A new table only: nothing existing changes, and nothing reads an active
definition to run a task until bindings (slice 5) and the engine (slice 3).

The revision id was chosen to be unique among open pull requests; it will be
re-chained when it lands after another migration.

Revision ID: 0072_workflow_definitions
Revises: 0072_audit_anchor_git_tag
Create Date: 2026-12-16 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0072_workflow_definitions"
down_revision = "0072_audit_anchor_git_tag"
branch_labels = None
depends_on = None

TABLE = "workflow_definitions"
ACTIVE_INDEX = "ux_workflow_definitions_active"


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString

    def user_fk(name: str) -> sa.Column:
        return sa.Column(name, sa.Integer(), sa.ForeignKey("users.id"), nullable=True)

    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("name", text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("lifecycle", text(), nullable=False),
        sa.Column("status", text(), nullable=False),
        sa.Column("graph", sa.JSON(), nullable=True),
        sa.Column("graph_sha256", text(), nullable=False),
        sa.Column("supersedes_id", sa.Integer(), nullable=True),
        sa.Column("created_by", text(), nullable=False),
        user_fk("created_by_user_id"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("activated_by", text(), nullable=True),
        user_fk("activated_by_user_id"),
        sa.Column("activated_at", sa.DateTime(), nullable=True),
        sa.Column("deactivated_by", text(), nullable=True),
        sa.Column("deactivated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("company_id", "name", "version"),
    )
    op.create_index(f"ix_{TABLE}_company_id", TABLE, ["company_id"])
    op.create_index(
        ACTIVE_INDEX,
        TABLE,
        ["company_id", "name"],
        unique=True,
        sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index(ACTIVE_INDEX, table_name=TABLE)
    op.drop_index(f"ix_{TABLE}_company_id", table_name=TABLE)
    op.drop_table(TABLE)
