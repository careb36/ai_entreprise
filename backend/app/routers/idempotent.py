"""The ``Idempotency-Key`` header of the routes that create something once.

``POST /v1/init_company``, ``POST /v1/companies/import`` and
``POST /v1/start_sprint`` take it. The header is
optional; without it a route behaves as if this module did not exist. A
refusal is ``{"code", "message"}``: 400 for a malformed key, 409 while the
first request runs, 422 when the key came with other content before
(``services/platform/idempotency.py``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import Header, HTTPException
from models import User
from pydantic import BaseModel
from services.platform import idempotency
from sqlmodel import Session

IdempotencyKeyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description=(
            "A unique string per intention, a UUID for one. The same request "
            "sent again with it within 24 hours gets the first result."
        ),
    ),
]


@contextmanager
def once(
    session: Session, user: User | None, endpoint: str, key: str | None, req: BaseModel
) -> Iterator[idempotency.Attempt]:
    """``idempotency.once`` with its refusals as HTTP answers."""
    try:
        with idempotency.once(session, user, endpoint, key, req) as attempt:
            yield attempt
    except idempotency.IdempotencyRefused as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": exc.detail}
        ) from exc
