"""SCIM Groups of one SSO connection: reads and writes (issue #717;
``docs/design/scim.md``, Groups; RFC 7644).

A group belongs to one connection and is looked up by it, so another
connection's token or id never reaches it (G-S1). Its members are resolved
only among the connection's live SCIM Users, never a break-glass account;
any other id refuses the whole request (G-E4). A connection holds at most
``MAX_GROUPS`` groups, and ``displayName`` is unique in it, compared without
case (RFC 7643 §4.2 makes it not case-exact).

Every write takes the group's lock (``locks.SCIM_GROUP``), re-reads it,
checks ``If-Match`` and moves ``version`` by a conditional update (412 when
it lost a race, G-T3). It writes the group, applies the mapping to the
people whose groups changed (``scim_group_sync``) and writes one
``scim_group_created``, ``_updated`` or ``_deleted`` audit row with the
request as the platform observed it (method, path, sha256 of the bytes
received, length), all in one commit. A write that changes nothing writes
nothing. A DELETE forgets the group and changes no team: a group no longer
pushed is absent, not empty (G-T2). Refusals are audited through
``scim_users.refuse``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from models import ScimGroup, ScimGroupMember, ScimToken, ScimUser, SsoConnection, User
from sqlalchemy import delete, func, update
from sqlmodel import Session, select

from services.platform import locks, scim_group_sync, scim_users, sso_flow
from services.platform import scim_group_protocol as gwire
from services.platform.agent_service import AgentService
from services.platform.scim_group_protocol import GroupBody, GroupState
from services.platform.scim_protocol import ScimError, if_match_holds

MAX_GROUPS = 1000


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def members_of(session: Session, group: ScimGroup) -> dict[str, tuple[int, str]]:
    """The group's members as ``{scim_id: (user_id, email)}``: live SCIM Users
    of its connection only."""
    rows = session.exec(
        select(ScimUser.scim_id, ScimUser.user_id, User.email)
        .join(ScimGroupMember, ScimGroupMember.user_id == ScimUser.user_id)
        .join(User, User.id == ScimUser.user_id)
        .where(
            ScimGroupMember.group_id == group.id,
            ScimUser.connection_id == group.connection_id,
            ScimUser.deleted_at.is_(None),
        )
    ).all()
    return {scim_id: (user_id, email) for scim_id, user_id, email in rows}


def state_of(session: Session, group: ScimGroup) -> GroupState:
    return GroupState(
        display_name=group.display_name,
        external_id=group.external_id,
        members=frozenset(members_of(session, group)),
    )


def page(
    session: Session,
    conn: SsoConnection,
    wanted: tuple[str, str] | None,
    start: int,
    size: int,
) -> tuple[int, list[ScimGroup]]:
    """The groups a filter matches (all without one), oldest first."""
    query = select(ScimGroup).where(ScimGroup.connection_id == conn.id)
    if wanted is not None:
        attribute, value = wanted
        if attribute == "displayName":
            query = query.where(
                func.lower(ScimGroup.display_name) == value.strip().lower()
            )
        elif attribute == "externalId":
            query = query.where(ScimGroup.external_id == value)
        else:
            query = query.where(ScimGroup.scim_id == value[:64])
    total = session.exec(select(func.count()).select_from(query.subquery())).one()
    if size <= 0:
        return int(total), []
    rows = session.exec(query.order_by(ScimGroup.id).offset(start - 1).limit(size))
    return int(total), list(rows.all())


def by_id(session: Session, conn: SsoConnection, scim_id: str) -> ScimGroup:
    row = session.exec(
        select(ScimGroup).where(
            ScimGroup.connection_id == conn.id, ScimGroup.scim_id == scim_id[:64]
        )
    ).first()
    if row is None:
        raise ScimError(404, "no such Group")
    return row


def _resolve(
    session: Session, conn: SsoConnection, ids: frozenset[str]
) -> dict[str, int]:
    """``{scim_id: user_id}`` for *ids*; 400 unless every one is a live SCIM
    User of *conn* and not a break-glass account (G-E4)."""
    if not ids:
        return {}
    rows = session.exec(
        select(ScimUser.scim_id, ScimUser.user_id, User.email)
        .join(User, User.id == ScimUser.user_id)
        .where(
            ScimUser.connection_id == conn.id,
            ScimUser.scim_id.in_(sorted(ids)),
            ScimUser.deleted_at.is_(None),
        )
    ).all()
    found = {
        scim_id: user_id
        for scim_id, user_id, email in rows
        if not sso_flow._break_glass_email(email)
    }
    if set(found) != set(ids):
        raise ScimError(400, "members: not a User of this connection", "invalidValue")
    return found


def _name_taken(
    session: Session, conn: SsoConnection, name: str, group_id: int | None
) -> bool:
    query = select(ScimGroup.id).where(
        ScimGroup.connection_id == conn.id,
        func.lower(ScimGroup.display_name) == name.lower(),
    )
    if group_id is not None:
        query = query.where(ScimGroup.id != group_id)
    return session.exec(query).first() is not None


def _audit(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    action: str,
    group: ScimGroup,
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
            "scim_group_id": group.scim_id,
            "display_name": group.display_name,
            "external_id": group.external_id,
            "request": observed,
        },
        result=result,
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def _sync(session, conn, token, group, observed, before, after) -> dict[str, int]:
    """Apply the mapping to whoever *before* → *after* can move."""
    people = scim_group_sync.affected(
        scim_group_sync.mapped_values(session, conn), before, after
    )
    return scim_group_sync.apply_people(
        session,
        conn,
        people,
        by=f"scim-token:{token.id}",
        details={"scim_group_id": group.scim_id, "request": observed},
    )


def create(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    body: GroupBody,
    observed: dict[str, Any],
) -> ScimGroup:
    """A new group for a POST (RFC 7644 §3.3). Creations of one connection
    are serialized, so the count and the name are checked against what the
    last one committed. Commits."""
    locks.in_transaction(session, locks.SCIM_GROUP, f"create:{conn.id}")
    try:
        count = session.exec(
            select(func.count()).where(ScimGroup.connection_id == conn.id)
        ).one()
        if count >= MAX_GROUPS:
            raise ScimError(
                400, f"a connection holds at most {MAX_GROUPS} groups", "invalidValue"
            )
        if _name_taken(session, conn, body.display_name, None):
            raise ScimError(409, "displayName: a group has it", "uniqueness")
        users = _resolve(session, conn, body.members or frozenset())
    except ScimError as exc:
        raise scim_users.refuse(session, conn, token, None, observed, exc) from exc
    group = ScimGroup(
        company_id=conn.company_id,
        connection_id=conn.id,
        scim_id=uuid.uuid4().hex,
        display_name=body.display_name,
        external_id=body.external_id,
    )
    session.add(group)
    session.flush()
    for user_id in sorted(set(users.values())):
        session.add(_member(conn, group, user_id))
    value = scim_group_sync.value_of(conn, group.display_name, group.external_id)
    tally = _sync(
        session,
        conn,
        token,
        group,
        observed,
        (None, set()),
        (value, set(users.values())),
    )
    _audit(
        session,
        conn,
        token,
        "scim_group_created",
        group,
        observed,
        members=len(users),
        ignored=body.ignored,
        **tally,
    )
    session.commit()
    session.refresh(group)
    return group


def _member(conn: SsoConnection, group: ScimGroup, user_id: int) -> ScimGroupMember:
    return ScimGroupMember(
        company_id=conn.company_id,
        connection_id=conn.id,
        group_id=group.id,
        user_id=user_id,
    )


def locked(
    session: Session, group: ScimGroup, if_match: str | None
) -> tuple[int, GroupState]:
    """Take the group's lock, re-read it and check ``If-Match``; the version
    the write is conditional on and the state it starts from."""
    locks.in_transaction(session, locks.SCIM_GROUP, group.id)
    session.refresh(group)
    state = state_of(session, group)
    if not if_match_holds(if_match, gwire.etag(group.version, state)):
        session.rollback()
        raise ScimError(412, "the resource changed: If-Match does not name its version")
    return group.version, state


def _bump(session: Session, group: ScimGroup, expected: int) -> None:
    moved = session.exec(
        update(ScimGroup)
        .where(ScimGroup.id == group.id, ScimGroup.version == expected)
        .values(version=expected + 1, updated_at=_now())
    )
    if moved.rowcount != 1:
        session.rollback()
        raise ScimError(412, "the resource changed while this request was applied")


def write(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    group: ScimGroup,
    before: GroupState,
    after: GroupState,
    observed: dict[str, Any],
    expected: int,
    ignored: list[str] | None = None,
) -> bool:
    """Replace *before* with *after* (PUT or PATCH), whole or not at all;
    whether anything changed. Commits."""
    if after == before:
        session.rollback()
        return False
    current = members_of(session, group)
    renamed = after.display_name.lower() != before.display_name.lower()
    if renamed:  # names are checked under the same lock as a creation
        locks.in_transaction(session, locks.SCIM_GROUP, f"create:{conn.id}")
    try:
        if renamed and _name_taken(session, conn, after.display_name, group.id):
            raise ScimError(409, "displayName: a group has it", "uniqueness")
        added = _resolve(session, conn, after.members - before.members)
    except ScimError as exc:
        raise scim_users.refuse(session, conn, token, None, observed, exc) from exc
    removed = {current[s][0] for s in before.members - after.members if s in current}
    old_ids = {current[s][0] for s in before.members if s in current}
    new_ids = (old_ids - removed) | set(added.values())
    old_value = scim_group_sync.value_of(conn, before.display_name, before.external_id)
    if removed:
        session.exec(
            delete(ScimGroupMember).where(
                ScimGroupMember.group_id == group.id,
                ScimGroupMember.user_id.in_(sorted(removed)),
            )
        )
    for user_id in sorted(set(added.values()) - old_ids):
        session.add(_member(conn, group, user_id))
    group.display_name, group.external_id = after.display_name, after.external_id
    session.add(group)
    _bump(session, group, expected)
    new_value = scim_group_sync.value_of(conn, after.display_name, after.external_id)
    tally = _sync(
        session,
        conn,
        token,
        group,
        observed,
        (old_value, old_ids),
        (new_value, new_ids),
    )
    _audit(
        session,
        conn,
        token,
        "scim_group_updated",
        group,
        observed,
        renamed_from=before.display_name
        if after.display_name != before.display_name
        else None,
        members_added=len(new_ids - old_ids),
        members_removed=len(old_ids - new_ids),
        ignored=ignored or [],
        **tally,
    )
    session.commit()
    return True


def remove(
    session: Session,
    conn: SsoConnection,
    token: ScimToken,
    group: ScimGroup,
    observed: dict[str, Any],
) -> None:
    """Forget the group (RFC 7644 §3.6). No team changes: a group no longer
    pushed is absent, not empty (G-T2). Commits."""
    count = session.exec(
        select(func.count()).where(ScimGroupMember.group_id == group.id)
    ).one()
    session.exec(delete(ScimGroupMember).where(ScimGroupMember.group_id == group.id))
    _audit(session, conn, token, "scim_group_deleted", group, observed, members=count)
    session.delete(group)
    session.commit()
