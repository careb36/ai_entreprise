"""What a SCIM Group push does to teams (issue #717; ``docs/design/scim.md``,
threats G-E1 to G-R1).

A pushed group is the provider's claim. It reaches teams only through the
connection's group mapping (#703), applied by the same two steps as the
sign-in and the directory sync (#716), ``sso_group_sync.evaluate_for`` and
``record``, so the same rules hold: the cap (never Owner), SSO-managed teams
of the company only, exclusions, manual exceptions kept, and a team never
makes anyone a member. The observation's source is ``scim`` and the actor
the SCIM token (``scim-token:<id>``).

**A person's reading** is the values of every group of the connection the
provider says they are in (``sso_groups.scim_group_value``), reduced as the
directory's is (``directory_reading``): the mapped values seen, the count and
the sha256. **What was said**: a team is emptied of someone only when every
value mapped to it is the value of a group the provider pushed
(``known``); a value no pushed group carries is *absent*, which removes
nobody (R7, threat G-T2).

**Who is evaluated**: only people whose groups changed in this request, and
only when the group's value (before or after) is mapped, so a push of an
unmapped group costs no evaluation (G-D1). Each person is written under the
``sso-groups`` lock of the company and person, as at sign-in, taken in
account-id order so two pushes never deadlock. A person who is not a member
of the company is skipped and nothing is recorded for them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from models import ScimGroup, ScimGroupMember, SsoConnection
from sqlalchemy import delete
from sqlmodel import Session, select

from services.platform import locks
from services.platform import sso_group_sync as groups
from services.platform import sso_groups as rules


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def value_of(conn: SsoConnection, display_name: str, external_id: str | None) -> str:
    return rules.scim_group_value(
        conn.preset, conn.groups_claim, display_name, external_id
    )


def pushed_values(session: Session, conn: SsoConnection) -> frozenset[str]:
    """The values of every group the connection's provider pushed."""
    rows = session.exec(
        select(ScimGroup.display_name, ScimGroup.external_id).where(
            ScimGroup.connection_id == conn.id
        )
    ).all()
    return frozenset(value_of(conn, name, external) for name, external in rows)


def values_of_person(session: Session, conn: SsoConnection, user_id: int) -> set[str]:
    rows = session.exec(
        select(ScimGroup.display_name, ScimGroup.external_id)
        .join(ScimGroupMember, ScimGroupMember.group_id == ScimGroup.id)
        .where(
            ScimGroup.connection_id == conn.id,
            ScimGroupMember.user_id == user_id,
        )
    ).all()
    return {value_of(conn, name, external) for name, external in rows}


def mapped_values(session: Session, conn: SsoConnection) -> set[str]:
    return {pair.group_value for pair in groups.mappings_of(session, conn.id)}


def affected(
    mapped: set[str],
    before: tuple[str | None, set[int]],
    after: tuple[str | None, set[int]],
) -> list[int]:
    """Whose reading a change from *before* to *after* (the group's value
    and members, the value ``None`` for a group that did not or no longer
    exists) can move; pure."""
    (old_value, old_members), (new_value, new_members) = before, after
    if old_value == new_value:
        return sorted(old_members ^ new_members) if new_value in mapped else []
    changed: set[int] = set()
    if old_value in mapped:
        changed |= old_members
    if new_value in mapped:
        changed |= new_members
    return sorted(changed)


def apply_people(
    session: Session,
    conn: SsoConnection,
    user_ids: list[int],
    *,
    by: str,
    details: dict[str, Any],
) -> dict[str, int]:
    """Evaluate and record the mapping for each of *user_ids* (not committed);
    the counts for the request's audit row. Nothing while the mapping is off
    (R22)."""
    tally = {"people_evaluated": 0, "memberships_added": 0, "memberships_removed": 0}
    if not conn.groups_enabled or not user_ids:
        return tally
    session.flush()
    known = pushed_values(session, conn)
    mapped = mapped_values(session, conn)
    for user_id in sorted(set(user_ids)):
        locks.in_transaction(session, locks.SSO_GROUPS, f"{conn.company_id}:{user_id}")
        reading = rules.directory_reading(
            values_of_person(session, conn, user_id), mapped
        )
        outcome, infos = groups.evaluate_for(
            session, conn, user_id, reading, known=known
        )
        if any(s["reason"] == rules.NOT_A_MEMBER for s in outcome.skipped):
            continue
        groups.record(
            session,
            conn,
            user_id,
            reading,
            outcome,
            infos,
            source=groups.SCIM,
            by=by,
            observed_at=_now(),
            details=details,
        )
        tally["people_evaluated"] += 1
        tally["memberships_added"] += len(outcome.add)
        tally["memberships_removed"] += len(outcome.remove)
    return tally


def forget_user(session: Session, conn: SsoConnection, user_id: int) -> int:
    """Drop *user_id* from every group of *conn* when its User is deleted
    (the resource is gone, so no group can name it); not committed."""
    result = session.exec(
        delete(ScimGroupMember).where(
            ScimGroupMember.connection_id == conn.id,
            ScimGroupMember.user_id == user_id,
        )
    )
    return int(result.rowcount or 0)
