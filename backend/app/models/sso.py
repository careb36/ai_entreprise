"""Single sign-on over OpenID Connect (issue #512, phase 3; ``docs/archive/design/SSO.md``).

- ``SsoConnection``  — a company's identity provider: one per company, written
  by an Owner. The client secret is encrypted with the Fernet key
  (``crypto.py``) and never leaves the backend through the API.
- ``SsoIdentity``    — an account's identity at a provider, ``(issuer, subject)``,
  never the email: once linked, it always resolves to the same account. Its
  ``directory_id`` is the id the directory group sync asks by (#716).
- ``SsoFlowState``   — the one-time values of a sign-in in flight: the login
  ``state`` (with its PKCE verifier, nonce and browser binding) and the
  handoff code the frontend exchanges for an access token. Only sha256 of
  the values the browser carries is stored.
- ``SsoDomain``      — an allowed domain's DNS verification: the token the
  backend issued for the company to publish, and the status the last
  definite DNS answer left (``services/platform/sso_domains.py``).
- ``SsoDomainCheck`` — each DNS check, append-only: when, why (the Owner, the
  re-check, a newer claim), the outcome and the TXT strings seen. The
  observation; the Owner's listing of a domain is only the claim.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Column, Index, UniqueConstraint
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


GROUP_ROLE_CAP_CHECK = "ck_sso_connections_group_role_cap"


class SsoConnection(SQLModel, table=True):
    __tablename__ = "sso_connections"
    __table_args__ = (
        # A group mapping never reaches Owner (issue #703, G1).
        CheckConstraint(
            "group_role_cap IN ('Viewer', 'Manager')", name=GROUP_ROLE_CAP_CHECK
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", unique=True, index=True)
    # What the login page's "Sign in with SSO" takes, beside an email domain.
    slug: str = Field(unique=True, index=True)
    # "generic" | "google" | "entra": a preset only fills the issuer.
    preset: str = "generic"
    tenant: str | None = None  # Entra's tenant id, for the issuer template
    issuer: str
    client_id: str
    client_secret: str | None = None  # crypto.encrypt_value; never returned
    allowed_domains: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    default_role: str = "Viewer"  # "Viewer" | "Manager"; never "Owner"
    auto_join: bool = False
    enabled: bool = False
    require_sso: bool = False
    # The last test: an observation of the provider (discovery and JWKS).
    tested_at: datetime | None = None
    test_ok: bool | None = None
    test_detail: str | None = None
    # Groups mapped to teams (issue #703; docs/archive/design/SSO_GROUP_MAPPING.md).
    groups_enabled: bool = False
    groups_claim: str = "groups"
    group_role_cap: str = "Viewer"  # "Viewer" | "Manager"; never "Owner"
    created_by: str | None = None
    created_at: datetime | None = Field(default_factory=_utcnow)
    updated_at: datetime | None = Field(default_factory=_utcnow)


class SsoIdentity(SQLModel, table=True):
    __tablename__ = "sso_identities"
    __table_args__ = (
        UniqueConstraint("issuer", "subject"),
        # One identity per account and provider (migration 0050): a second
        # link racing past the check fails here, as ``identity_conflict``.
        Index("ux_sso_identities_user_issuer", "user_id", "issuer", unique=True),
    )

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", index=True)
    connection_id: int | None = Field(default=None, index=True)
    issuer: str
    subject: str
    email: str | None = None  # the address the provider gave at the last sign-in
    # The directory's immutable id of the person, observed at the last sign-in
    # (issue #716): Entra's ``oid`` when ``tid`` is the connection's tenant,
    # Google's ``sub``. What the directory group sync asks the directory by.
    directory_id: str | None = None
    created_at: datetime | None = Field(default_factory=_utcnow)
    last_login_at: datetime | None = None


class SsoFlowState(SQLModel, table=True):
    __tablename__ = "sso_flow_states"

    id: int | None = Field(default=None, primary_key=True)
    kind: str  # "login" | "handoff"
    key_hash: str = Field(unique=True, index=True)
    connection_id: int | None = None
    user_id: int | None = None
    nonce: str | None = None
    code_verifier: str | None = None
    binding_hash: str | None = None
    expires_at: datetime
    created_at: datetime | None = Field(default_factory=_utcnow)


class SsoDomain(SQLModel, table=True):
    __tablename__ = "sso_domains"
    __table_args__ = (UniqueConstraint("company_id", "domain"),)

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    domain: str = Field(index=True)
    # Issued by the backend (secrets.token_urlsafe), never chosen by the Owner.
    token: str
    # Listed before verification existed (migration 0049): usable during
    # the grace period (SSO_LEGACY_DOMAIN_GRACE, SSO_LEGACY_DOMAIN_GRACE_DAYS).
    legacy: bool = False
    status: str = "unverified"  # "unverified" | "verified"
    verified_at: datetime | None = None  # the check that found the token
    last_checked_at: datetime | None = None
    last_outcome: str | None = None
    created_at: datetime | None = Field(default_factory=_utcnow)


class SsoDomainCheck(SQLModel, table=True):
    __tablename__ = "sso_domain_checks"

    id: int | None = Field(default=None, primary_key=True)
    # No foreign key to sso_domains: the history outlives a removed domain.
    company_id: int = Field(foreign_key="companies.id", index=True)
    domain: str = Field(index=True)
    checked_at: datetime = Field(default_factory=_utcnow)
    trigger: str  # "owner" | "recheck" | "conflict"
    requested_by: str | None = None  # the Owner's email, for "owner"
    # "verified" | "no_match" | "not_found" | "unavailable" | "verified_elsewhere"
    outcome: str
    answer: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    detail: str | None = None
