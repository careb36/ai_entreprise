"""What a SCIM deactivation leaves behind for the rest of the platform (issue #717).

A SCIM deactivation (``active: false`` or DELETE) sets
``ScimUser.deactivated_at``. While it is set:

- the person's SSO sign-in does not rejoin the company through auto-join
  (``deprovisioned``, read by ``sso_flow.resolve_identity``), so a provider
  that still issues them an assertion cannot undo the deactivation;
- SCIM may give the membership back (``active: true``), since SCIM took it.

An Owner's own membership change (an accepted invitation, a removal by an
Owner, an access review's removal) supersedes it: ``owner_changed`` clears
the mark and the tombstone, so a later ``active: true`` cannot reverse an
Owner's removal, and a person an Owner invited back is the provider's to
see again. This module imports only the models, so the sign-in, the
invitations and the member routes can use it without a cycle.
"""

from __future__ import annotations

from datetime import UTC, datetime

from models import ScimUser
from sqlmodel import Session, select


def deprovisioned(session: Session, connection_id: int | None, user_id: int) -> bool:
    """Whether SCIM deactivated *user_id* through *connection_id* and no
    Owner has changed their membership since."""
    if connection_id is None:
        return False
    return (
        session.exec(
            select(ScimUser.id).where(
                ScimUser.connection_id == connection_id,
                ScimUser.user_id == user_id,
                ScimUser.deactivated_at.is_not(None),
            )
        ).first()
        is not None
    )


def owner_changed(session: Session, company_id: int, user_id: int) -> int:
    """Clear SCIM's mark and tombstone on *user_id* in *company_id* after a
    membership change no SCIM request made; how many resources changed. The
    caller commits."""
    rows = session.exec(
        select(ScimUser).where(
            ScimUser.company_id == company_id,
            ScimUser.user_id == user_id,
            (ScimUser.deactivated_at.is_not(None)) | (ScimUser.deleted_at.is_not(None)),
        )
    ).all()
    now = datetime.now(UTC).replace(tzinfo=None)
    for row in rows:
        row.deactivated_at = None
        row.deleted_at = None
        row.version += 1
        row.updated_at = now
        session.add(row)
    return len(rows)
