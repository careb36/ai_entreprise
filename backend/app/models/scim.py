"""SCIM 2.0 provisioning, deprovisioning first (issue #717; ``docs/design/scim.md``).

- ``ScimToken`` — the bearer token one SSO connection's identity provider
  presents to ``/v1/scim/v2/{connection_id}``. An Owner issues and rotates
  it; only its sha256 is stored, and the raw value is shown once. At most
  one is live per connection: issuing a new one revokes the old.
- ``ScimUser``  — a person as the provider's SCIM client sees them through
  one connection: the opaque ``scim_id`` the API answers with (never the
  account's id), the provider's ``externalId`` (a claim, kept as it said)
  and the resource's version for ``If-Match``. Whether the person is active
  is not stored here: it is observed from the company's membership.
"""

from datetime import UTC, datetime

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class ScimToken(SQLModel, table=True):
    __tablename__ = "scim_tokens"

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
    version: int = 1
    # When SCIM took the membership away; only then may SCIM give it back
    # (a person an Owner removed comes back by an Owner's hand).
    deactivated_at: datetime | None = None
    created_at: datetime | None = Field(default_factory=_utcnow)
    updated_at: datetime | None = Field(default_factory=_utcnow)
