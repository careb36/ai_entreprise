"""SCIM 2.0 provisioning, deprovisioning first (issue #717; ``docs/design/scim.md``).

- ``ScimToken`` — the bearer token one SSO connection's identity provider
  presents to ``/v1/scim/v2/{connection_id}``. An Owner issues and rotates
  it; only its sha256 is stored, and the raw value is shown once. At most
  one is live per connection (``ux_scim_tokens_live``): issuing a new one
  revokes the old.
- ``ScimUser``  — a person as the provider's SCIM client sees them through
  one connection: the opaque ``scim_id`` the API answers with (never the
  account's id), the provider's ``externalId`` (a claim, kept as it said),
  the resource's write counter, when SCIM took the membership away and the
  tombstone a DELETE leaves. Whether the person is active is not stored
  here: it is observed from the company's membership.
- ``ScimGroup`` and ``ScimGroupMember`` — a group the provider pushed and
  who it says is in it (both the provider's claims, kept as it said them).
  They change teams only through the group mapping
  (``services/platform/scim_group_sync.py``); a group never makes anyone a
  member of the company.
"""

from datetime import UTC, datetime

from sqlalchemy import Index, UniqueConstraint, text
from sqlmodel import Field, SQLModel

LIVE_TOKEN_INDEX = "ux_scim_tokens_live"


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class ScimToken(SQLModel, table=True):
    __tablename__ = "scim_tokens"
    __table_args__ = (
        # At most one live token per connection, whatever races past the
        # issue's lock (review of #801).
        Index(
            LIVE_TOKEN_INDEX,
            "connection_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
            sqlite_where=text("revoked_at IS NULL"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    connection_id: int = Field(
        foreign_key="sso_connections.id", ondelete="CASCADE", index=True
    )
    token_hash: str = Field(unique=True, index=True)  # sha256 of the raw token
    created_by: str | None = None  # the Owner's email
    created_by_user_id: int | None = None
    created_at: datetime | None = Field(default_factory=_utcnow)
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_reason: str | None = None  # "rotated" | "revoked"


class ScimUser(SQLModel, table=True):
    __tablename__ = "scim_users"
    __table_args__ = (UniqueConstraint("connection_id", "user_id"),)

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    connection_id: int = Field(
        foreign_key="sso_connections.id", ondelete="CASCADE", index=True
    )
    user_id: int = Field(foreign_key="users.id", index=True)
    scim_id: str = Field(unique=True, index=True)  # uuid4 hex, never the user id
    external_id: str | None = None  # the provider's externalId: its claim
    version: int = 1  # every SCIM write moves it, by a conditional update
    # When SCIM took the membership away. Only then may SCIM give it back,
    # and while it is set the person's SSO sign-in does not rejoin through
    # auto-join. An Owner's own membership change clears it
    # (``services/platform/scim_marks.owner_changed``).
    deactivated_at: datetime | None = None
    # The tombstone a DELETE leaves: the resource answers 404 from then on,
    # and ``deactivated_at`` stays with it.
    deleted_at: datetime | None = None
    created_at: datetime | None = Field(default_factory=_utcnow)
    updated_at: datetime | None = Field(default_factory=_utcnow)


class ScimGroup(SQLModel, table=True):
    __tablename__ = "scim_groups"
    __table_args__ = (UniqueConstraint("connection_id", "display_name"),)

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    connection_id: int = Field(
        foreign_key="sso_connections.id", ondelete="CASCADE", index=True
    )
    scim_id: str = Field(unique=True, index=True)  # uuid4 hex
    display_name: str  # the provider's claim, at most 256 characters
    external_id: str | None = None  # the provider's claim
    version: int = 1  # every SCIM write moves it, by a conditional update
    created_at: datetime | None = Field(default_factory=_utcnow)
    updated_at: datetime | None = Field(default_factory=_utcnow)


class ScimGroupMember(SQLModel, table=True):
    __tablename__ = "scim_group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id"),)

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    connection_id: int = Field(
        foreign_key="sso_connections.id", ondelete="CASCADE", index=True
    )
    group_id: int = Field(foreign_key="scim_groups.id", ondelete="CASCADE", index=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    added_at: datetime | None = Field(default_factory=_utcnow)
