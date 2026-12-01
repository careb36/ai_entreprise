"""SCIM Users of one SSO connection: who is visible, deprovisioning first
(issue #717; ``docs/design/scim.md``; RFC 7644).

**Who a connection sees.** A member of the connection's company whose email
is in one of its allowed domains, or who signed in through it (an identity
at its issuer); and anyone it already holds a ``ScimUser`` for. Never a
break-glass account (``SSO_BREAK_GLASS_EMAILS``): the operator's way in
stays out of the provider's reach. Anyone else is a 404, so a token cannot
probe or touch people of another company (cross-tenant writes, S2).

**Active** is observed, not stored: a person is active while they are a
member of the company. Deactivating (``active: false``, or DELETE) removes
the membership and their teams in that company (``teams.drop_memberships``,
which also ends their SSO holds), revokes every API token they created
there, and revokes every browser session they have (a session is not
company-scoped; ``docs/archive/design/SESSIONS.md``, S5), all with the audit
row in one commit. The audit row names the token that asked and the request
as the platform observed it (method, path, the sha256 of the bytes received
and their length), never the body. The company's last Owner is never
deactivated (409, audited): a stolen token cannot lock a company out.

**Provisioning** (creating or reactivating a member) follows the sign-in's
rules: only while the connection is enabled with auto-join, only for an
address in a domain the company proved by DNS, never for an account that
exists outside the company (``sso_flow.resolve_identity``), and always at
the connection's default role, Viewer or Manager, never Owner. A role the
provider sends is ignored (``scim_protocol``). An existing member's role,
teams and manual exceptions are never changed by SCIM. Reactivation gives
back only a membership SCIM itself took (``ScimUser.deactivated_at``): a
person an Owner removed comes back by an Owner's hand (409, audited).

Setting a state that already holds writes nothing: deactivating twice is a
no-op answered with the resource (idempotent, so a replayed request is
harmless). ``If-Match`` against ``meta.version`` refuses a stale write.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from models import (
    AuditLog,
    CompanyMember,
    ScimToken,
    ScimUser,
    SsoConnection,
    SsoIdentity,
    User,
)
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from services.platform import api_tokens, sessions, sso_domains, sso_flow, teams
from services.platform.agent_service import AgentService
from services.platform.scim_protocol import Changes, ScimError

REFUSAL_AUDIT_EVERY = timedelta(hours=1)
REFUSED_ACTION = "scim_request_refused"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _member(session: Session, company_id: int, user_id: int) -> CompanyMember | None:
    return session.exec(
        select(CompanyMember).where(
            CompanyMember.company_id == company_id, CompanyMember.user_id == user_id
        )
    ).first()


def is_active(session: Session, conn: SsoConnection, user_id: int) -> bool:
    return _member(session, conn.company_id, user_id) is not None


def _domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


def _mapping(session: Session, conn: SsoConnection, user_id: int) -> ScimUser | None:
    return session.exec(
        select(ScimUser).where(
            ScimUser.connection_id == conn.id, ScimUser.user_id == user_id
        )
    ).first()


def _visible_member(session: Session, conn: SsoConnection, user: User) -> bool:
    if not is_active(session, conn, user.id):
        return False
    if _domain(user.email) in (conn.allowed_domains or []):
        return True
    return (
        session.exec(
            select(SsoIdentity.id).where(
                SsoIdentity.user_id == user.id, SsoIdentity.issuer == conn.issuer
            )
        ).first()
        is not None
    )


def _ensure(session: Session, conn: SsoConnection, user: User) -> ScimUser:
    row = _mapping(session, conn, user.id)
    if row is None:
        row = ScimUser(
            company_id=conn.company_id,
            connection_id=conn.id,
            user_id=user.id,
            scim_id=uuid.uuid4().hex,
        )
        session.add(row)
        try:
            session.commit()
        except IntegrityError:
            # Two requests saw the person first at once: keep the winner's.
            session.rollback()
            return _mapping(session, conn, user.id)
        session.refresh(row)
    return row


def visible(
    session: Session, conn: SsoConnection, user: User | None
) -> ScimUser | None:
    """The connection's ``ScimUser`` for *user* when the connection may see
    them (created on first sight), else ``None``."""
    if user is None or sso_flow._break_glass_email(user.email):
        return None
    row = _mapping(session, conn, user.id)
    if row is not None or not _visible_member(session, conn, user):
        return row
    return _ensure(session, conn, user)


def by_id(session: Session, conn: SsoConnection, scim_id: str) -> tuple[ScimUser, User]:
    row = session.exec(
        select(ScimUser).where(
            ScimUser.connection_id == conn.id, ScimUser.scim_id == scim_id[:64]
        )
    ).first()
    user = session.get(User, row.user_id) if row is not None else None
    if row is None or user is None or sso_flow._break_glass_email(user.email):
        raise ScimError(404, "no such User")
    return row, user


def search(
    session: Session, conn: SsoConnection, wanted: tuple[str, str] | None
) -> list[tuple[ScimUser, User]]:
    """The Users a filter matches (all the connection sees without one),
    oldest first."""
    if wanted is not None:
        attribute, value = wanted
        if attribute == "id":
            try:
                return [by_id(session, conn, value)]
            except ScimError:
                return []
        if attribute == "userName":
            user = session.exec(
                select(User).where(func.lower(User.email) == value.strip().lower())
            ).first()
            row = visible(session, conn, user)
            return [(row, user)] if row is not None else []
        rows = session.exec(
            select(ScimUser).where(
                ScimUser.connection_id == conn.id, ScimUser.external_id == value
            )
        ).all()
        found = [(row, session.get(User, row.user_id)) for row in rows]
        return [
            (row, user)
            for row, user in found
            if user is not None and not sso_flow._break_glass_email(user.email)
        ]
    members = session.exec(
        select(User)
        .join(CompanyMember, CompanyMember.user_id == User.id)
        .where(CompanyMember.company_id == conn.company_id)
    ).all()
    for user in members:
        visible(session, conn, user)
    rows = session.exec(
        select(ScimUser).where(ScimUser.connection_id == conn.id).order_by(ScimUser.id)
    ).all()
    out = []
    for row in rows:
        user = session.get(User, row.user_id)
        if user is not None and not sso_flow._break_glass_email(user.email):
            out.append((row, user))
    return out


def _audit(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    action: str,
    row: ScimUser,
    observed: dict[str, Any],
    **result: Any,
) -> None:
    AgentService().audit_interaction(
        session=session,
        company_id=conn.company_id,
        interaction_id=f"scim:{conn.id}",
        agent_id=f"scim-token:{token.id}",
        action=action,
        details={
            "connection_id": conn.id,
            "scim_id": row.scim_id,
            "user_id": row.user_id,
            "request": observed,
        },
        result=result,
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def refuse(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    row: ScimUser | None,
    observed: dict[str, Any],
    error: ScimError,
) -> ScimError:
    """Audit a refused write (OWASP ASVS 5.0 V16.3.2), at most once per
    connection, person and reason an hour; the error to raise."""
    since = _now() - REFUSAL_AUDIT_EVERY
    recent = session.exec(
        select(AuditLog).where(
            AuditLog.company_id == conn.company_id,
            AuditLog.action == REFUSED_ACTION,
            AuditLog.interaction_id == f"scim:{conn.id}",
            AuditLog.created_at >= since,
        )
    ).all()
    scim_id = row.scim_id if row is not None else None
    if not any(
        (r.details or {}).get("scim_id") == scim_id
        and (r.result or {}).get("reason") == error.detail
        for r in recent
    ):
        AgentService().audit_interaction(
            session=session,
            company_id=conn.company_id,
            interaction_id=f"scim:{conn.id}",
            agent_id=f"scim-token:{token.id}",
            action=REFUSED_ACTION,
            details={"connection_id": conn.id, "scim_id": scim_id, "request": observed},
            result={
                "outcome": "refused",
                "status": error.status,
                "reason": error.detail,
            },
            decision_signature=None,
            cost_tokens=0,
        )
    return error


def _last_owner(session: Session, member: CompanyMember) -> bool:
    if member.human_role != "Owner":
        return False
    owners = session.exec(
        select(CompanyMember.id).where(
            CompanyMember.company_id == member.company_id,
            CompanyMember.human_role == "Owner",
        )
    ).all()
    return len(owners) <= 1


def deactivate(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    row: ScimUser,
    user: User,
    observed: dict[str, Any],
    delete: bool = False,
) -> bool:
    """End *user*'s access to the company (and, with *delete*, forget the
    SCIM resource); whether anything changed. Commits."""
    member = _member(session, conn.company_id, user.id)
    if member is not None and _last_owner(session, member):
        raise refuse(
            session,
            conn,
            token,
            row,
            observed,
            ScimError(409, "the company's last Owner cannot be deactivated"),
        )
    if member is None and not delete:
        return False
    result: dict[str, Any] = {"was_member": member is not None}
    if member is not None:
        result["human_role"] = member.human_role
        session.delete(member)
        result["teams_left"] = teams.drop_memberships(
            session, conn.company_id, user.id, by=f"scim-token:{token.id}"
        )
        result["api_tokens_revoked"] = api_tokens.revoke_created_by(
            session, conn.company_id, user.id, user.email
        )
        result["sessions_ended"] = sessions.revoke_users(
            session, [user.id], "scim_deprovisioned", commit=False
        )
    action = "scim_user_deleted" if delete else "scim_user_deactivated"
    _audit(session, conn, token, action, row, observed, **result)
    if delete:
        session.delete(row)
    else:
        if member is not None:
            row.deactivated_at = _now()
        row.version += 1
        row.updated_at = _now()
        session.add(row)
    session.commit()
    return True


def _may_provision(session: Session, conn: SsoConnection, email: str) -> None:
    if not (conn.enabled and conn.auto_join):
        raise ScimError(403, "provisioning needs the connection enabled with auto-join")
    if sso_flow._break_glass_email(email):
        raise ScimError(403, "a break-glass account is not provisioned by SCIM")
    domain = _domain(email)
    if domain not in (conn.allowed_domains or []) or not sso_domains.usable(
        session, conn.company_id, domain
    ):
        raise ScimError(
            400, "userName: not in a domain the company verified by DNS", "invalidValue"
        )


def _join(session: Session, conn: SsoConnection, user: User) -> str:
    role = conn.default_role if conn.default_role in ("Viewer", "Manager") else "Viewer"
    session.add(
        CompanyMember(company_id=conn.company_id, user_id=user.id, human_role=role)
    )
    return role


def _may_reactivate(
    session: Session, conn: SsoConnection, row: ScimUser, user: User
) -> None:
    """Refuse giving back a membership that SCIM did not take: a person an
    Owner removed comes back only by an Owner's hand, whatever the provider
    still says (a periodic PUT with ``active: true``)."""
    if row.deactivated_at is None:
        raise ScimError(
            409, "removed by an Owner, not by SCIM: an Owner adds them back"
        )
    _may_provision(session, conn, user.email)


def reactivate(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    row: ScimUser,
    user: User,
    observed: dict[str, Any],
) -> bool:
    """Make *user* a member again, at the default role; whether anything
    changed. Commits."""
    if is_active(session, conn, user.id):
        return False
    try:
        _may_reactivate(session, conn, row, user)
    except ScimError as exc:
        raise refuse(session, conn, token, row, observed, exc) from exc
    role = _join(session, conn, user)
    row.deactivated_at = None
    row.version += 1
    row.updated_at = _now()
    session.add(row)
    _audit(
        session, conn, token, "scim_user_reactivated", row, observed, human_role=role
    )
    session.commit()
    return True


def provision(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    changes: Changes,
    observed: dict[str, Any],
) -> tuple[ScimUser, User]:
    """A new member for a POST (RFC 7644 §3.3); 409 ``uniqueness`` for an
    address that already has an account. Commits."""
    email = changes.user_name or ""
    try:
        _may_provision(session, conn, email)
        if changes.active is False:
            raise ScimError(400, "a new User is created active", "invalidValue")
        taken = session.exec(
            select(User).where(func.lower(User.email) == email)
        ).first()
        if taken is not None:
            raise ScimError(409, "userName: an account with it exists", "uniqueness")
    except ScimError as exc:
        raise refuse(session, conn, token, None, observed, exc) from exc
    user = User(email=email, full_name=changes.display_name or email, password_hash="")
    session.add(user)
    session.flush()
    role = _join(session, conn, user)
    row = ScimUser(
        company_id=conn.company_id,
        connection_id=conn.id,
        user_id=user.id,
        scim_id=uuid.uuid4().hex,
        external_id=changes.external_id,
    )
    session.add(row)
    session.flush()
    _audit(
        session, conn, token, "scim_user_provisioned", row, observed, human_role=role
    )
    session.commit()
    session.refresh(row)
    return row, user


def apply(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    row: ScimUser,
    user: User,
    changes: Changes,
    observed: dict[str, Any],
) -> None:
    """A PUT or PATCH on an existing User. The address is the account's and
    may not change here; ``externalId`` is the provider's to set. Commits."""
    if changes.user_name is not None and changes.user_name != user.email.lower():
        raise refuse(
            session,
            conn,
            token,
            row,
            observed,
            ScimError(400, "userName cannot change here", "mutability"),
        )
    member = _member(session, conn.company_id, user.id)
    # Every refusal before any change: a PATCH applies whole or not at all
    # (RFC 7644 §3.5.2).
    if changes.active is False and member is not None and _last_owner(session, member):
        raise refuse(
            session,
            conn,
            token,
            row,
            observed,
            ScimError(409, "the company's last Owner cannot be deactivated"),
        )
    if changes.active is True and member is None:
        try:
            _may_reactivate(session, conn, row, user)
        except ScimError as exc:
            raise refuse(session, conn, token, row, observed, exc) from exc
    external = None if changes.clear_external_id else changes.external_id
    if (changes.clear_external_id or changes.external_id is not None) and (
        external != row.external_id
    ):
        _audit(
            session,
            conn,
            token,
            "scim_user_updated",
            row,
            observed,
            external_id_before=row.external_id,
            external_id_after=external,
        )
        row.external_id = external
        row.version += 1
        row.updated_at = _now()
        session.add(row)
    # deactivate and reactivate commit the externalId change with theirs.
    if changes.active is False:
        deactivate(session, conn, token, row, user, observed)
    elif changes.active is True:
        reactivate(session, conn, token, row, user, observed)
    session.commit()
