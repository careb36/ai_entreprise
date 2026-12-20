"""The MCP tools a company holds to be read-only: ``mcp_servers.read_only_tools``
(issue #934).

A tool's ``readOnlyHint`` annotation is its server's claim, and the MCP
specification says to treat it as untrusted; it no longer keeps a delivery's
risk tier down. This JSON list of tool names, set by a Manager in the
server's definition (``readOnlyTools``) and audited when it changes, is what
does. NULL for every existing server: until a Manager lists a tool, every MCP
call raises the tier to at least ``medium``.

The revision id is this change's own; it may be renumbered at merge if
another migration lands first.

Revision ID: 0081_mcp_read_only_tools
Revises: 0080_review_thread_state
Create Date: 2026-12-18 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0081_mcp_read_only_tools"
down_revision = "0080_review_thread_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("mcp_servers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("read_only_tools", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("mcp_servers", schema=None) as batch_op:
        batch_op.drop_column("read_only_tools")
