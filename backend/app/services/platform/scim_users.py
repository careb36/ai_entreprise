"""SCIM Users of one SSO connection: the writes, deprovisioning first
(issue #717; ``docs/design/scim.md``; RFC 7644). Who is visible, and how a
User reads, is ``scim_directory``.

**Deactivating** (``active: false``, or DELETE) removes the membership and
the person's teams in that company (``teams.drop_memberships``, which also
ends their SSO holds), revokes every API token they created there, and
revokes every browser session they have (a session is not company-scoped;
``docs/archive/design/SESSIONS.md``, S5), with the audit row, in one commit.
The audit row names the token that asked and the request as the platform
observed it (method, path, the sha256 of the bytes received and their
length), never the body. It marks the resource (``deactivated_at``), so the
person's SSO sign-in does not rejoin through auto-join
(``scim_marks.deprovisioned``); DELETE also leaves a tombstone
(``deleted_at``), with the mark kept. The company's last Owner is never
deactivated (409, audited): every Owner removal takes the company's
``locks.COMPANY_OWNERS`` before counting and holds it to the commit, so two
at once cannot both pass the count.

**Provisioning** (creating or reactivating a member) follows the sign-in's
rules: only while the connection is enabled with auto-join, only for an
address in a domain the company proved by DNS, never for an account that
already exists, and always at the connection's default role, Viewer or
Manager, never Owner. A role the provider sends is ignored
(``scim_protocol``). Reactivation gives back only a membership SCIM itself
took: an Owner's own membership change clears the mark
(``scim_marks.owner_changed``), so a provider's ``active: true`` cannot
reverse an Owner's removal (409, audited).

**Concurrency.** A write takes the resource's lock (``locks.SCIM_USER``),
re-reads it and checks ``If-Match`` against the current validator; every
write then moves ``version`` by a conditional update on the version it
checked, so a write that lost a race is a 412, never a silent overwrite.
Setting a state that already holds writes nothing (idempotent).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from models import AuditLog, CompanyMember, ScimToken, ScimUser, SsoConnection, User
from sqlalchemy import func, update
from sqlmodel import Session, select

from services.platform import (
    api_tokens,
    locks,
    scim_directory,
    scim_group_sync,
    sessions,
    sso_domains,
    sso_flow,
    teams,
)
from services.platform.agent_service import AgentService
from services.platform.scim_protocol import Changes, ScimError, if_match_holds

REFUSAL_AUDIT_EVERY = timedelta(hours=1)
REFUSED_ACTION = "scim_request_refused"
LAST_OWNER = "the company's last Owner cannot be deactivated"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _member(session: Session, company_id: int, user_id: int) -> CompanyMember | None:
    return session.exec(
        select(CompanyMember).where(
            CompanyMember.company_id == company_id, CompanyMember.user_id == user_id
        )
    ).first()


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
    """Drop what the request had begun and audit the refusal (OWASP ASVS 5.0
    V16.3.2), at most once per connection, person and reason an hour; the
    error to raise."""
    session.rollback()
    scim_id = row.scim_id if row is not None else None
    since = _now() - REFUSAL_AUDIT_EVERY
    recent = session.exec(
        select(AuditLog).where(
            AuditLog.company_id == conn.company_id,
            AuditLog.action == REFUSED_ACTION,
            AuditLog.interaction_id == f"scim:{conn.id}",
            AuditLog.created_at >= since,
        )
    ).all()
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


def locked(
    session: Session,
    conn: SsoConnection,
    row: ScimUser,
    user: User,
    if_match: str | None,
) -> int:
    """Take the resource's lock, re-read it and check ``If-Match`` against
    its current validator; the version every write of this request is
    conditional on (412 when the header names another)."""
    locks.in_transaction(session, locks.SCIM_USER, row.id)
    session.refresh(row)
    session.refresh(user)
    if not if_match_holds(
        if_match, scim_directory.current_etag(session, conn, row, user)
    ):
        session.rollback()
        raise ScimError(412, "the resource changed: If-Match does not name its version")
    return row.version


def _bump(session: Session, row: ScimUser, expected: int) -> None:
    """Move the version from *expected*, or 412 when another write did first."""
    moved = session.exec(
        update(ScimUser)
        .where(ScimUser.id == row.id, ScimUser.version == expected)
        .values(version=expected + 1, updated_at=_now())
    )
    if moved.rowcount != 1:
        session.rollback()
        raise ScimError(412, "the resource changed while this request was applied")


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


def _take(
    session: Session, conn: SsoConnection, token: ScimToken, user: User, member
) -> dict[str, Any]:
    """Remove *member* and what hangs on it; the audit row's result."""
    session.delete(member)
    return {
        "was_member": True,
        "human_role": member.human_role,
        "teams_left": teams.drop_memberships(
            session, conn.company_id, user.id, by=f"scim-token:{token.id}"
        ),
        "api_tokens_revoked": api_tokens.revoke_created_by(
            session, conn.company_id, user.id, user.email
        ),
        "sessions_ended": sessions.revoke_users(
            session, [user.id], "scim_deprovisioned", commit=False
        ),
    }


def _owner_check(session, conn, token, row, observed) -> CompanyMember | None:
    """The member, after the company's Owner lock is taken; 409 for the last
    Owner. The lock is held to the caller's commit."""
    locks.in_transaction(session, locks.COMPANY_OWNERS, conn.company_id)
    member = _member(session, conn.company_id, row.user_id)
    if member is not None and _last_owner(session, member):
        raise refuse(session, conn, token, row, observed, ScimError(409, LAST_OWNER))
    return member


def deactivate(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    row: ScimUser,
    user: User,
    observed: dict[str, Any],
    expected: int,
    delete: bool = False,
) -> bool:
    """End *user*'s access to the company (and, with *delete*, tombstone the
    resource); whether anything changed. Commits."""
    member = _owner_check(session, conn, token, row, observed)
    if member is None and not delete:
        session.rollback()
        return False
    result = (
        _take(session, conn, token, user, member)
        if member is not None
        else {"was_member": False}
    )
    if member is not None:
        row.deactivated_at = _now()
    if delete:
        row.deleted_at = _now()
        result["groups_left"] = scim_group_sync.forget_user(session, conn, user.id)
    session.add(row)
    _bump(session, row, expected)
    action = "scim_user_deleted" if delete else "scim_user_deactivated"
    _audit(session, conn, token, action, row, observed, **result)
    session.commit()
    return True


def _may_provision(session: Session, conn: SsoConnection, email: str) -> None:
    if not (conn.enabled and conn.auto_join):
        raise ScimError(403, "provisioning needs the connection enabled with auto-join")
    if sso_flow._break_glass_email(email):
        raise ScimError(403, "a break-glass account is not provisioned by SCIM")
    domain = email.rsplit("@", 1)[-1].lower()
    if domain not in (conn.allowed_domains or []) or not sso_domains.usable(
        session, conn.company_id, domain
    ):
        raise ScimError(
            400, "userName: not in a domain the company verified by DNS", "invalidValue"
        )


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


def _join(session: Session, conn: SsoConnection, user: User) -> str:
    role = conn.default_role if conn.default_role in ("Viewer", "Manager") else "Viewer"
    session.add(
        CompanyMember(company_id=conn.company_id, user_id=user.id, human_role=role)
    )
    return role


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
    expected: int,
) -> None:
    """A PUT or PATCH on an existing User, whole or not at all (RFC 7644
    §3.5.2): every refusal before any change. The address is the account's
    and may not change here; ``externalId`` is the provider's. Commits."""
    if changes.user_name is not None and changes.user_name != user.email.lower():
        raise refuse(
            session,
            conn,
            token,
            row,
            observed,
            ScimError(400, "userName cannot change here", "mutability"),
        )
    if changes.active is False:
        member = _owner_check(session, conn, token, row, observed)
    else:
        member = _member(session, conn.company_id, user.id)
    give_back = changes.active is True and member is None
    if give_back:
        try:
            _may_reactivate(session, conn, row, user)
        except ScimError as exc:
            raise refuse(session, conn, token, row, observed, exc) from exc
    events: list[tuple[str, dict[str, Any]]] = []
    external = None if changes.clear_external_id else changes.external_id
    if (changes.clear_external_id or changes.external_id is not None) and (
        external != row.external_id
    ):
        events.append(
            (
                "scim_user_updated",
                {"external_id_before": row.external_id, "external_id_after": external},
            )
        )
        row.external_id = external
    if changes.active is False and member is not None:
        events.append(
            ("scim_user_deactivated", _take(session, conn, token, user, member))
        )
        row.deactivated_at = _now()
    elif give_back:
        role = _join(session, conn, user)
        row.deactivated_at = None
        # The teams the deactivation dropped come back only through the
        # mapping of the groups the provider still says (issue #717, Groups).
        groups = scim_group_sync.apply_people(
            session,
            conn,
            [user.id],
            by=f"scim-token:{token.id}",
            details={"scim_id": row.scim_id, "request": observed},
        )
        events.append(("scim_user_reactivated", {"human_role": role, **groups}))
    if not events:
        session.rollback()
        return
    session.add(row)
    _bump(session, row, expected)
    for action, result in events:
        _audit(session, conn, token, action, row, observed, **result)
    session.commit()
