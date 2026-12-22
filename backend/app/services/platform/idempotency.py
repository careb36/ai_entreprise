"""A creation asked for twice under one ``Idempotency-Key`` happens once.

A browser that loses the answer to "create a company" or "start a sprint"
cannot know whether it was done. It sends the request again with the same key
and gets the first result, instead of a second company or sprint.

After the IETF httpapi draft ``draft-ietf-httpapi-idempotency-key-header-09``
and Stripe's idempotent requests (API v2: what failed is run again, only what
succeeded is replayed):

- **Scope.** A key belongs to one caller (an account, or one API token) and
  one endpoint. Another caller's identical key is another key, so nobody can
  read a stored result by guessing.
- **Same transaction.** ``Attempt.keep`` adds the key and the result to the
  caller's session, which commits them with the work. Either both are there
  or neither is: a failed attempt stores nothing and the key can be used
  again.
- **The guarantee is the unique constraint** ``uq_idempotency_keys_scope``.
  A second transaction that did the same work cannot store the key, so it
  rolls back whole. The lock below only spares it the work.
- **Still running: 409.** The attempt holds a lock on the key until its
  transaction ends (``locks.held_by_transaction``), so an attempt that dies
  leaves no key marked as running.
- **Same key, other content: 422.** The request is compared by the sha256 the
  backend computes over what the caller sent, in a canonical form.

Results are kept for at least 24 hours, as Stripe keeps them; the janitor
deletes them after that (``backend/janitor/retention.py``) and a company's go with the
company. A key used again after that is a new key.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from fastapi.encoders import jsonable_encoder
from models import IdempotencyKey, User
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from services.platform import locks

KEY_MAX = 255
# Printable ASCII but the quote, the backslash and the space: what a
# structured-field string holds with nothing to escape.
_KEY = re.compile(rf"[!#-\[\]-~]{{1,{KEY_MAX}}}")
NO_ACCOUNT = 0  # The caller's id when the deployment asks for no sign-in.

INVALID = "idempotency_key_invalid"
IN_PROGRESS = "idempotency_in_progress"
REUSED = "idempotency_key_reused"
_REFUSALS = {
    INVALID: (400, f"Idempotency-Key must be 1 to {KEY_MAX} printable characters"),
    IN_PROGRESS: (
        409,
        "The first request with this Idempotency-Key is still running: "
        + "wait a moment and send it again",
    ),
    REUSED: (422, "This Idempotency-Key was already used for a different request"),
}


class IdempotencyRefused(Exception):
    def __init__(self, code: str):
        self.status, self.detail = _REFUSALS[code]
        super().__init__(self.detail)
        self.code = code


def parse_key(header: str) -> str:
    """The key in *header*: the draft's quoted string, or bare as Stripe's clients send it."""
    key = header.strip()
    if len(key) >= 2 and key[0] == key[-1] == '"':
        key = key[1:-1]
    if not _KEY.fullmatch(key):
        raise IdempotencyRefused(INVALID)
    return key


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def fingerprint(request: BaseModel) -> str:
    """The sha256 of what the caller sent.

    Fields left out stay out, so a default added by a new version of the
    backend does not make the same request look different.
    """
    sent = request.model_dump(mode="json", exclude_unset=True)
    return _sha256(json.dumps(sent, sort_keys=True, separators=(",", ":")))


@dataclass
class Attempt:
    """One request under a key; without a key it changes nothing."""

    session: Session
    scope: dict[str, Any] | None = None  # caller, endpoint, key_hash
    request_hash: str = ""
    replay: dict[str, Any] | None = field(default=None)  # The first result, if any.

    def keep(self, result: dict[str, Any], company_id: int) -> None:
        """Add the key and *result* to the transaction; the caller commits it."""
        if self.scope is None:
            return
        self.session.flush()  # The work's own errors are not the key's.
        self.session.add(
            IdempotencyKey(
                **self.scope,
                request_hash=self.request_hash,
                company_id=company_id,
                result=jsonable_encoder(result),
            )
        )
        try:
            self.session.flush()
        except IntegrityError as exc:
            # Another transaction stored the key. The company is this one's own
            # or was read in it, so its foreign key holds.
            raise IdempotencyRefused(IN_PROGRESS) from exc


def _find(session: Session, scope: dict[str, Any]) -> IdempotencyKey | None:
    return session.exec(select(IdempotencyKey).filter_by(**scope)).first()


@contextmanager
def once(
    session: Session, user: User | None, endpoint: str, key: str | None, req: BaseModel
) -> Iterator[Attempt]:
    """Run the body once per *key* of this caller on *endpoint*.

    Yields an ``Attempt``: when its ``replay`` is set, answer that and do
    nothing; else do the work, ``keep`` the result and commit, all in
    *session*'s one transaction. Check the caller's role before entering.
    An error rolls the transaction back.
    """
    if key is None:
        yield Attempt(session)
        return
    scope = {
        # Negative for an API token (``api_tokens``), so never an account's.
        "caller": user.id if user is not None and user.id else NO_ACCOUNT,
        "endpoint": endpoint,
        "key_hash": _sha256(parse_key(key)),
    }
    attempt = Attempt(session, scope, fingerprint(req))
    ident = f"{scope['caller']}:{endpoint}:{scope['key_hash']}"
    with locks.held_by_transaction(session, locks.IDEMPOTENCY_KEY, ident) as mine:
        try:
            if not mine:
                raise IdempotencyRefused(IN_PROGRESS)
            stored = _find(session, scope)
            if stored is not None:
                if stored.request_hash != attempt.request_hash:
                    raise IdempotencyRefused(REUSED)
                attempt.replay = dict(stored.result)
            yield attempt
        except BaseException:
            session.rollback()  # Releases the lock now, not when the session closes.
            raise
        if attempt.replay is not None:
            session.rollback()
