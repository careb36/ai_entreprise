"""Emergency changes (issue #831; ``docs/archive/design/SEGREGATION_OF_DUTIES.md``, (5)).

- ``emergency_changes``: one row per release or held delivery a Manager let
  through as an emergency while segregation of duties refused it: the
  subject, the reason, the requesters read from the records, who declared it
  and when, the deadline and the after-the-fact approval by another person.
- ``sod_policies`` gains ``emergency_cap`` (at most this many in a rolling 30
  days; 0 turns the path off) and ``emergency_deadline_hours`` (72 by
  default): an existing policy gets the defaults.

A new table and two columns with defaults: no existing row changes meaning.

The revision id is unique so that it cannot collide with another open pull
request's 0072; it may be renumbered when it merges.

Revision ID: 0072_sod_emergency
Revises: 0071
Create Date: 2026-12-08 10:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0072_sod_emergency"
down_revision = "0071"
branch_labels = None
depends_on = None


def _user(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("users.id"), nullable=True)


def _audit(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), sa.ForeignKey("audit_log.id"), nullable=True)


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    with op.batch_alter_table("sod_policies", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("emergency_cap", sa.Integer(), nullable=False, server_default="3")
        )
        batch_op.add_column(
            sa.Column(
                "emergency_deadline_hours",
                sa.Integer(),
                nullable=False,
                server_default="72",
            )
        )
    op.create_table(
        "emergency_changes",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("action", text(), nullable=False),
        sa.Column("subject_kind", text(), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("subject", sa.JSON(), nullable=True),
        sa.Column("reason", text(), nullable=False),
        sa.Column("requesters", sa.JSON(), nullable=True),
        sa.Column("declared_by", text(), nullable=False),
        _user("declared_by_user_id"),
        sa.Column("declared_at", sa.DateTime(), nullable=False),
        sa.Column("deadline", sa.DateTime(), nullable=False),
        sa.Column("approved_by", text(), nullable=True),
        _user("approved_by_user_id"),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("approval_note", text(), nullable=True),
        _audit("audit_log_id"),
        _audit("approval_audit_log_id"),
    )
    op.create_index(
        "ix_emergency_changes_company_id", "emergency_changes", ["company_id"]
    )
    op.create_index(
        "ix_emergency_changes_declared_at", "emergency_changes", ["declared_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_emergency_changes_declared_at", table_name="emergency_changes")
    op.drop_index("ix_emergency_changes_company_id", table_name="emergency_changes")
    op.drop_table("emergency_changes")
    with op.batch_alter_table("sod_policies", schema=None) as batch_op:
        batch_op.drop_column("emergency_deadline_hours")
        batch_op.drop_column("emergency_cap")
