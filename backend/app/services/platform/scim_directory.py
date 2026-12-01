"""Which people an SSO connection's SCIM client sees, and how they read
(issue #717; ``docs/design/scim.md``; RFC 7644 §3.4).

**Who a connection sees.** A member of the connection's company whose email
is in one of its allowed domains, or who signed in through it (an identity
at its issuer); and anyone it already holds a live ``ScimUser`` for. Never
a break-glass account (``SSO_BREAK_GLASS_EMAILS``), and never someone whose
resource a DELETE tombstoned. Anyone else is a 404, so a token cannot probe
or touch people of another company (cross-tenant writes, S2).

Visibility, counting and paging are one set-based query
(``visible_query``); ``page`` materializes the missing ``ScimUser`` rows of
the selected page only, in one commit, so a listing costs the page, not the
directory. **Active** is observed, not stored: a person is active while they
are a member of the company.
"""

from __future__ import annotations

import uuid
from typing import Any

from models import CompanyMember, ScimUser, SsoConnection, SsoIdentity, User
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from services.platform import scim_protocol as wire
from services.platform import sso_flow
from services.platform.scim_protocol import ScimError


def is_active(session: Session, conn: SsoConnection, user_id: int) -> bool:
    return (
        session.exec(
            select(CompanyMember.id).where(
                CompanyMember.company_id == conn.company_id,
                CompanyMember.user_id == user_id,
            )
        ).first()
        is not None
    )


def visible_query(session: Session, conn: SsoConnection, extra: Any = None):
    """A ``select(User)`` of everyone *conn* sees (and *extra* narrows)."""
    reasons = [
        func.lower(User.email).like(f"%@{domain}")
        for domain in (conn.allowed_domains or [])
    ]
    reasons.append(
        User.id.in_(
            select(SsoIdentity.user_id).where(SsoIdentity.issuer == conn.issuer)
        )
    )
    members = (
        select(CompanyMember.user_id)
        .join(User, User.id == CompanyMember.user_id)
        .where(CompanyMember.company_id == conn.company_id, or_(*reasons))
    )
    mapped = select(ScimUser.user_id).where(
        ScimUser.connection_id == conn.id, ScimUser.deleted_at.is_(None)
    )
    tombstoned = select(ScimUser.user_id).where(
        ScimUser.connection_id == conn.id, ScimUser.deleted_at.is_not(None)
    )
    query = select(User).where(
        or_(User.id.in_(members), User.id.in_(mapped)),
        User.id.not_in(tombstoned),
    )
    glass = sso_flow.break_glass_emails()
    if glass:
        query = query.where(func.lower(User.email).not_in(glass))
    return query.where(extra) if extra is not None else query


def _materialize(
    session: Session, conn: SsoConnection, users: list[User]
) -> list[tuple[ScimUser, User]]:
    """Each user's ``ScimUser``, the missing ones created in one commit."""
    if not users:
        return []

    def existing() -> dict[int, ScimUser]:
        rows = session.exec(
            select(ScimUser).where(
                ScimUser.connection_id == conn.id,
                ScimUser.user_id.in_([u.id for u in users]),
            )
        ).all()
        return {row.user_id: row for row in rows}

    found = existing()
    missing = [u for u in users if u.id not in found]
    if missing:
        for user in missing:
            session.add(
                ScimUser(
                    company_id=conn.company_id,
                    connection_id=conn.id,
                    user_id=user.id,
                    scim_id=uuid.uuid4().hex,
                )
            )
        try:
            session.commit()
        except IntegrityError:
            # Another request saw some of them first: keep its rows.
            session.rollback()
        found = existing()
    return [(found[u.id], u) for u in users if u.id in found]


def page(
    session: Session,
    conn: SsoConnection,
    wanted: tuple[str, str] | None,
    start: int,
    size: int,
) -> tuple[int, list[tuple[ScimUser, User]]]:
    """The total a filter matches (everyone the connection sees without one)
    and the page from 1-based *start*, oldest account first."""
    extra = None
    if wanted is not None:
        attribute, value = wanted
        if attribute == "userName":
            extra = func.lower(User.email) == value.strip().lower()
        else:
            column = ScimUser.scim_id if attribute == "id" else ScimUser.external_id
            extra = User.id.in_(
                select(ScimUser.user_id).where(
                    ScimUser.connection_id == conn.id,
                    ScimUser.deleted_at.is_(None),
                    column == value,
                )
            )
    query = visible_query(session, conn, extra)
    total = session.exec(select(func.count()).select_from(query.subquery())).one()
    if size <= 0:
        return int(total), []
    users = list(
        session.exec(query.order_by(User.id).offset(start - 1).limit(size)).all()
    )
    return int(total), _materialize(session, conn, users)


def by_id(session: Session, conn: SsoConnection, scim_id: str) -> tuple[ScimUser, User]:
    """A live resource of *conn* and its account; 404 otherwise."""
    row = session.exec(
        select(ScimUser).where(
            ScimUser.connection_id == conn.id,
            ScimUser.scim_id == scim_id[:64],
            ScimUser.deleted_at.is_(None),
        )
    ).first()
    user = session.get(User, row.user_id) if row is not None else None
    if row is None or user is None or sso_flow._break_glass_email(user.email):
        raise ScimError(404, "no such User")
    return row, user


def current_etag(
    session: Session, conn: SsoConnection, row: ScimUser, user: User
) -> str:
    return wire.etag(
        row.version,
        user.email,
        user.full_name,
        row.external_id,
        is_active(session, conn, user.id),
    )
