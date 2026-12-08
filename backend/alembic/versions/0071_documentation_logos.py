"""The logos an Owner uploads for the documentation export's cover (issue #694):
``documentation_logos``.

One row per company and digest: the PNG the backend re-encoded from the
upload (``services/planning/project_docs/doc_logo.py``), the sha256 the
backend computed over it, its size in pixels and who uploaded it. A row is
never edited; a template version names a logo by its digest, and every
export recomputes the digest over the stored bytes before drawing it.

A new table only: nothing existing changes, and no export draws a logo until
an Owner uploads one and saves a template that names it.

Follows 0070 (SSO directory sync, #716).

Revision ID: 0071
Revises: 0070
Create Date: 2026-12-07 12:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa
import sqlmodel

from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade() -> None:
    text = sqlmodel.sql.sqltypes.AutoString
    op.create_table(
        "documentation_logos",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "company_id", sa.Integer(), sa.ForeignKey("companies.id"), nullable=False
        ),
        sa.Column("sha256", text(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("media_type", text(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", text(), nullable=True),
        sa.Column(
            "uploaded_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("token_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("company_id", "sha256"),
    )
    op.create_index(
        "ix_documentation_logos_company_id", "documentation_logos", ["company_id"]
    )


def downgrade() -> None:
    op.drop_table("documentation_logos")
