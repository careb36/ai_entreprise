"""The directory group sync of an SSO connection (issue #716; ``docs/design/sso-group-sync.md``).

- ``SsoDirectorySync``    — one per connection: the Owner's configuration
  (the provider, the credential's public part, the encrypted secret) and the
  scheduler's own state (when it last ran, why it failed, how long it backs
  off, where its cursor is, whether an Owner released the removal guard).
  The secret is ``crypto.encrypt_value``'s and never leaves the backend.
- ``SsoDirectorySyncRun`` — what each run observed and did: its outcome and
  named reason, how many people were read, applied, skipped or absent, and
  the memberships it added and removed. Append-only, so an Owner can see why
  a sync degraded.

What a person's groups were is in ``sso_group_observations`` with
``source = 'directory_sync'``: only the matched values, the count and the
backend's sha256 (#703, decision 4).
"""

from datetime import UTC, datetime

from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class SsoDirectorySync(SQLModel, table=True):
    __tablename__ = "sso_directory_syncs"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    connection_id: int = Field(
        foreign_key="sso_connections.id", ondelete="CASCADE", unique=True, index=True
    )
    provider: str  # "entra" | "google": the connection's preset when saved
    enabled: bool = False
    # Entra: the app registration's client id; Google: the service account.
    client_id: str
    secret: str | None = None  # crypto.encrypt_value; never returned
    key_id: str | None = None  # Google: the key's id, sent as ``kid``
    subject: str | None = None  # Google: the admin acted as (delegation)
    created_by: str | None = None
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    # The scheduler's state: an observation of the runs, not configuration.
    last_run_at: datetime | None = None
    last_ok_at: datetime | None = None
    last_outcome: str | None = None  # ok | failed | held | skipped
    last_reason: str | None = None
    failures: int = 0  # consecutive failed runs
    backoff_until: datetime | None = None
    cursor_user_id: int = 0  # the run continues after this account id
    guard_released_by: int | None = None  # an Owner's account id
    guard_released_at: datetime | None = None


class SsoDirectorySyncRun(SQLModel, table=True):
    __tablename__ = "sso_directory_sync_runs"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    connection_id: int = Field(index=True)  # no foreign key: outlives it
    provider: str
    started_at: datetime = Field(default_factory=_utcnow)
    finished_at: datetime | None = None
    outcome: str  # ok | failed | held | skipped
    reason: str
    people_read: int = 0
    people_applied: int = 0  # people whose memberships changed
    people_unchanged: int = 0
    people_skipped: int = 0  # stale reads, no longer members
    people_absent: int = 0  # unknown to the directory
    memberships_added: int = 0
    memberships_removed: int = 0
    removals_held: int = 0  # what the removal guard held back
    requests: int = 0
    retry_after_seconds: int | None = None
