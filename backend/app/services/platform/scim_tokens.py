"""The SCIM bearer token of an SSO connection (issue #717; ``docs/design/scim.md``).

One token per connection, never shared between companies or connections:
an Owner issues it, and issuing again rotates it (the old one is revoked in
the same commit, so there is never a moment with two). Only its sha256 is
stored; the raw value is shown once (OWASP ASVS 5.0 V13.3, NIST SP 800-63B
§5.1.1.2 for a high-entropy secret, where a fast hash suffices). The token
starts with ``PREFIX`` so a secret scanner can find a leaked one and so it is
never mistaken for an API token (``fab_``).

``authenticate`` is the only way into ``/v1/scim/v2/{connection_id}``: the
token must be live **and** belong to the connection the path names, so a
token cannot write into another company (cross-tenant writes, threat S2 of
the design). A refusal is audited ``scim_auth_refused`` at most once per
connection and hour, so a scanner cannot flood the chain; an unknown
connection is refused the same way and writes nothing (no company chain).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from models import AuditLog, ScimToken, SsoConnection
from sqlmodel import Session, select

from services.platform import locks
from services.platform.agent_service import AgentService

PREFIX = "fscim_"
MAX_TOKEN_CHARS = 256
REFUSAL_AUDIT_EVERY = timedelta(hours=1)
AUTH_REFUSED_ACTION = "scim_auth_refused"
ISSUE_REFUSED_ACTION = "scim_token_issue_refused"
# last_used_at is written at most this often, not on every request.
TOUCH_EVERY = timedelta(minutes=1)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def live(session: Session, connection_id: int) -> ScimToken | None:
    return session.exec(
        select(ScimToken).where(
            ScimToken.connection_id == connection_id,
            ScimToken.revoked_at.is_(None),
        )
    ).first()


def _audit(
    session: Session, conn: SsoConnection, actor: str, action: str, **result: Any
) -> None:
    AgentService().audit_interaction(
        session=session,
        company_id=conn.company_id,
        interaction_id=f"scim:{conn.id}",
        agent_id=actor,
        action=action,
        details={"connection_id": conn.id},
        result=result,
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def _all_live(session: Session, connection_id: int) -> list[ScimToken]:
    return list(
        session.exec(
            select(ScimToken).where(
                ScimToken.connection_id == connection_id,
                ScimToken.revoked_at.is_(None),
            )
        ).all()
    )


def issue(
    session: Session, conn: SsoConnection, email: str, user_id: int | None
) -> tuple[ScimToken, str]:
    """A new token for *conn*, revoking the live one; audited
    ``scim_token_issued`` (``rotated`` names the old token). Commits.

    Serialized per connection (``locks.SCIM_TOKEN``, held to the commit), so
    two Owners rotating at once cannot both keep a token; the partial unique
    index ``ux_scim_tokens_live`` refuses a second live row in any case."""
    locks.in_transaction(session, locks.SCIM_TOKEN, conn.id)
    now = _now()
    olds = _all_live(session, conn.id)
    for row in olds:
        row.revoked_at, row.revoked_reason = now, "rotated"
        session.add(row)
    session.flush()  # the old rows leave the index before the new one enters
    old = olds[0] if olds else None
    raw = PREFIX + secrets.token_urlsafe(32)
    token = ScimToken(
        company_id=conn.company_id,
        connection_id=conn.id,
        token_hash=_hash(raw),
        created_by=email,
        created_by_user_id=user_id,
        created_at=now,
    )
    session.add(token)
    session.flush()
    _audit(
        session,
        conn,
        f"human:{email}",
        "scim_token_issued",
        token_id=token.id,
        rotated=old.id if old is not None else None,
    )
    session.commit()
    session.refresh(token)
    return token, raw


def revoke(session: Session, conn: SsoConnection, email: str) -> bool:
    """Revoke every live token of *conn* (audited ``scim_token_revoked``);
    whether there was one. Commits. Serialized as ``issue`` is."""
    locks.in_transaction(session, locks.SCIM_TOKEN, conn.id)
    tokens = _all_live(session, conn.id)
    if not tokens:
        session.rollback()
        return False
    now = _now()
    for token in tokens:
        token.revoked_at, token.revoked_reason = now, "revoked"
        session.add(token)
        _audit(session, conn, f"human:{email}", "scim_token_revoked", token_id=token.id)
    session.commit()
    return True


def serialize(token: ScimToken | None) -> dict[str, Any] | None:
    """What an Owner sees: never the value or its hash."""
    if token is None:
        return None
    return {
        "id": token.id,
        "created_by": token.created_by,
        "created_at": token.created_at.isoformat() if token.created_at else None,
        "last_used_at": (
            token.last_used_at.isoformat() if token.last_used_at else None
        ),
    }


def bearer(authorization: str | None) -> str | None:
    """The token of an ``Authorization: Bearer`` header, or ``None``."""
    scheme, _, value = (authorization or "").partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value or len(value) > MAX_TOKEN_CHARS:
        return None
    return value


def _audited_lately(session: Session, conn: SsoConnection, action: str) -> bool:
    since = _now() - REFUSAL_AUDIT_EVERY
    return (
        session.exec(
            select(AuditLog.id).where(
                AuditLog.company_id == conn.company_id,
                AuditLog.action == action,
                AuditLog.interaction_id == f"scim:{conn.id}",
                AuditLog.created_at >= since,
            )
        ).first()
        is not None
    )


def audit_issue_refused(
    session: Session,
    conn: SsoConnection,
    email: str,
    sign_in_method: str | None,
    reason: str,
) -> None:
    """Record a refused issue (OWASP ASVS 5.0 V16.3.2), at most once per
    connection and hour. Commits."""
    if _audited_lately(session, conn, ISSUE_REFUSED_ACTION):
        return
    _audit(
        session,
        conn,
        f"human:{email}",
        ISSUE_REFUSED_ACTION,
        outcome="refused",
        reason=reason,
        sign_in_method=sign_in_method,
    )
    session.commit()


def _audit_refusal(session: Session, conn: SsoConnection, reason: str) -> None:
    if _audited_lately(session, conn, AUTH_REFUSED_ACTION):
        return
    _audit(
        session,
        conn,
        "system:scim",
        AUTH_REFUSED_ACTION,
        outcome="refused",
        reason=reason,
    )
    session.commit()


def authenticate(
    session: Session, connection_id: int, authorization: str | None
) -> tuple[SsoConnection, ScimToken] | None:
    """The connection and its token when *authorization* carries the live
    token of *connection_id*; ``None`` otherwise (the caller answers 401)."""
    conn = session.get(SsoConnection, connection_id)
    if conn is None:
        return None
    raw = bearer(authorization)
    token = (
        session.exec(
            select(ScimToken).where(ScimToken.token_hash == _hash(raw))
        ).first()
        if raw
        else None
    )
    if token is None or token.revoked_at is not None:
        _audit_refusal(session, conn, "missing" if raw is None else "invalid")
        return None
    if token.connection_id != conn.id:
        # Another connection's live token: the cross-tenant attempt the
        # path binding exists for.
        _audit_refusal(session, conn, "other_connection")
        return None
    now = _now()
    if token.last_used_at is None or now - token.last_used_at >= TOUCH_EVERY:
        token.last_used_at = now
        session.add(token)
        session.commit()
    return conn, token
