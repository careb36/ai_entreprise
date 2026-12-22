"""The first result of a creation, kept for a repeat of the same request.

``IdempotencyKey``: one row per caller, endpoint and ``Idempotency-Key``,
written in the transaction that did the work
(``services/platform/idempotency.py``). The unique constraint is what makes a
key work once. The key is stored as its sha256. The janitor deletes the rows
after a day or more (``backend/janitor/retention.py``).
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, Index, UniqueConstraint
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class IdempotencyKey(SQLModel, table=True):
    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint(
            "caller", "endpoint", "key_hash", name="uq_idempotency_keys_scope"
        ),
        Index("ix_idempotency_keys_created_at", "created_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    # An account's id, minus an API token's id, or 0 without sign-in. Never
    # null: a null would not conflict with another null.
    caller: int
    endpoint: str
    key_hash: str
    request_hash: str
    company_id: int = Field(foreign_key="companies.id")
    result: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(default_factory=_utcnow)
