"""The git tag anchor and the coverage monitor (issue #830;
``docs/archive/design/AUDIT_ANCHORS.md``): four columns on
``audit_anchor_settings``.

- ``git_tag``: the Owner's choice to sign a tag ``fabrique/audit/<seq>`` in the
  project's repository at each sprint close (off by default).
- ``coverage_alert``, ``coverage_alert_at``: the coverage monitor's last state
  (``covered``, ``stale``, ``mismatch``, ``empty``) and when it changed, so a
  status that leaves ``covered`` alerts once.
- ``coverage_checked_at``: when the monitor last checked the company.

Nullable columns and a boolean with a server default: nothing existing
changes, and nothing is signed until an Owner turns ``git_tag`` on.

The revision id is unique on its own; it may be renumbered when merged after
another migration on 0071.

Revision ID: 0072_audit_anchor_git_tag
Revises: 0072_sod_emergency
Create Date: 2026-12-08 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0072_audit_anchor_git_tag"
down_revision = "0072_sod_emergency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    with op.batch_alter_table("audit_anchor_settings") as batch:
        batch.add_column(
            sa.Column("git_tag", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("coverage_alert", text(), nullable=True))
        batch.add_column(sa.Column("coverage_alert_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("coverage_checked_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("audit_anchor_settings") as batch:
        batch.drop_column("coverage_checked_at")
        batch.drop_column("coverage_alert_at")
        batch.drop_column("coverage_alert")
        batch.drop_column("git_tag")
