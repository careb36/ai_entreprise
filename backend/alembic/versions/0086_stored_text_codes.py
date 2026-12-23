"""The code of a stored text the platform wrote, beside its English sentence.

``agent_messages.body_code`` and ``sprints.pause_code`` hold what
``services/contracts/text_codes.fields`` gives (``message_key``,
``message_params``, ``message_quote``), so a page says a message between roles
and a sprint's pause reason in the reader's language. Both are nullable and no
existing row changes: a row without a code shows its stored sentence.
Downgrading drops the codes and keeps the sentences.

The revision id is this change's own; it may be renumbered and re-chained at
merge if another migration lands first.

Revision ID: 0086_stored_text_codes
Revises: 0085_idempotency_keys
Create Date: 2026-12-22 21:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0086_stored_text_codes"
down_revision = "0085_idempotency_keys"
branch_labels = None
depends_on = None

COLUMNS = (("agent_messages", "body_code"), ("sprints", "pause_code"))


def upgrade() -> None:
    for table, column in COLUMNS:
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(sa.Column(column, sa.JSON(), nullable=True))


def downgrade() -> None:
    for table, column in reversed(COLUMNS):
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column(column)
