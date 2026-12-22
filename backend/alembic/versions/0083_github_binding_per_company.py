"""A GitHub repository is bound per company (issue #955).

``github_repo_bindings`` was unique by ``(owner, repo)`` over the whole
deployment, so the first company to bind a name kept every other one from it.
It becomes unique by ``(company_id, owner, repo)``: each company binds with its
own webhook secret, and a delivery goes to the binding whose secret signed it.

No row changes. The old constraint is found by its columns, because its name
was the database's choice. Downgrading fails while two companies hold the same
repository: remove one of the bindings first.

The revision id is this change's own; it may be renumbered and re-chained at
merge if another migration lands first.

Revision ID: 0083_github_binding_per_company
Revises: 0082_release_workflow_runs
Create Date: 2026-12-22 03:00:00 UTC
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0083_github_binding_per_company"
down_revision = "0082_release_workflow_runs"
branch_labels = None
depends_on = None

TABLE = "github_repo_bindings"
NEW = "uq_github_repo_bindings_company_repo"
OLD = "github_repo_bindings_owner_repo_key"
# SQLite does not name an unnamed constraint; this gives it OLD's name.
CONVENTION = {"uq": "%(table_name)s_%(column_0_name)s_%(column_1_name)s_key"}


def _unique(columns: list[str]) -> list[str]:
    """The names of the table's unique constraints over exactly *columns*."""
    return [
        constraint["name"] or OLD
        for constraint in sa.inspect(op.get_bind()).get_unique_constraints(TABLE)
        if constraint["column_names"] == columns
    ]


def upgrade() -> None:
    old = _unique(["owner", "repo"])
    with op.batch_alter_table(TABLE, naming_convention=CONVENTION) as batch:
        for name in old:
            batch.drop_constraint(name, type_="unique")
        batch.create_unique_constraint(NEW, ["company_id", "owner", "repo"])


def downgrade() -> None:
    with op.batch_alter_table(TABLE, naming_convention=CONVENTION) as batch:
        batch.drop_constraint(NEW, type_="unique")
        batch.create_unique_constraint(OLD, ["owner", "repo"])
