"""A connection's directory group sync, configured by an Owner (issue #716;
``docs/design/sso-group-sync.md``).

``save`` stores the credential that reads the connection's directory:

- *Entra* (``entra`` preset): an app registration's client id (a GUID) and
  client secret. The token is asked at the connection's own tenant, and the
  app is granted only ``User.ReadBasic.All`` and ``GroupMember.Read.All``
  (application), the least-privileged pair for ``getMemberGroups``. The
  mapping must use the ``groups`` claim: the directory answers group ids.
- *Google* (``google`` preset): a service account key, as the JSON file
  Google issues or as its PEM key with the account's address in
  ``client_id``, with an optional admin address to act as (domain-wide
  delegation). Only the account's address, the key id and the RSA key are
  kept; ``token_uri`` and the rest of the file are ignored, since the hosts
  are fixed in ``directory_client``.

The secret (Entra's client secret, Google's private key) is Fernet-encrypted,
refused when no key is configured, and never returned: ``view`` says only
``has_secret``. An omitted secret keeps the stored one. Saving, removing and
releasing the removal guard each write one audit row naming the fields
changed, never a value.

``status`` is what the Owner reads: ``off``, ``never_run``, ``ok``,
``failing``, ``held`` (the removal guard), ``skipped`` (a named reason the
sync cannot run) or ``stale`` (no successful run for ``stale_after``).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import crypto
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from models import SsoConnection, SsoDirectorySync, SsoDirectorySyncRun, User
from sqlmodel import Session, select

from services.platform import sso_groups as rules
from services.platform.agent_service import AgentService

PROVIDERS = ("entra", "google")
GUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
SERVICE_ACCOUNT_RE = re.compile(
    r"^[a-z0-9][a-z0-9\-]{0,99}@[a-z0-9][a-z0-9.\-]{0,200}\.gserviceaccount\.com$"
)
ADDRESS_RE = re.compile(r"^[^@\s]{1,64}@[a-z0-9](?:[a-z0-9.\-]{0,251}[a-z0-9])?$")
KEY_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,128}$")
MAX_SECRET_CHARS = 16_384
MIN_RSA_BITS = 2048
STALE_AFTER = timedelta(hours=24)
RUNS_SHOWN = 20
FIELDS = ("enabled", "client_id", "key_id", "subject")
SETUP = {
    "entra": {
        "permissions": ["User.ReadBasic.All", "GroupMember.Read.All"],
        "permission_type": "Application",
        "claim": rules.DEFAULT_CLAIM,
    },
    "google": {
        "scopes": ["https://www.googleapis.com/auth/admin.directory.group.readonly"],
        "values": "group addresses",
    },
}


class DirectoryConfigError(ValueError):
    """A configuration that cannot be saved; ``status`` and ``detail`` say why."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class CredentialUnreadable(RuntimeError):
    """The stored secret cannot be decrypted (the Fernet key changed)."""


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _settings():
    from config import settings

    return settings


def row(session: Session, conn: SsoConnection) -> SsoDirectorySync | None:
    return session.exec(
        select(SsoDirectorySync).where(SsoDirectorySync.connection_id == conn.id)
    ).first()


def enabled(session: Session, conn: SsoConnection) -> bool:
    """Whether the connection's directory sync is on, for its current preset."""
    sync = row(session, conn)
    return bool(
        sync is not None
        and sync.enabled
        and sync.secret
        and sync.provider == conn.preset
    )


def interval() -> timedelta | None:
    """How often a connection is synced; ``None`` when the operator turned it off."""
    minutes = int(_settings().SSO_GROUP_SYNC_INTERVAL_MINUTES)
    return timedelta(minutes=minutes) if minutes > 0 else None


def stale_after() -> timedelta:
    every = interval()
    return max(STALE_AFTER, 3 * every) if every else STALE_AFTER


def _google_key(secret: str, client_id: str | None) -> tuple[str, str, str | None]:
    """The service account's address, its PEM key and its key id, from a JSON
    key file or a bare PEM key; nothing else of the file is kept."""
    key_id = None
    text = secret.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise DirectoryConfigError(422, "secret: not a JSON key file") from exc
        if not isinstance(data, dict) or data.get("type") != "service_account":
            raise DirectoryConfigError(422, "secret: not a service account key file")
        address, text, key_id = (
            data.get("client_email"),
            data.get("private_key"),
            data.get("private_key_id"),
        )
        if client_id and address != client_id:
            raise DirectoryConfigError(
                422, "client_id: not the service account the key file names"
            )
        client_id = address
    if not isinstance(text, str) or not isinstance(client_id, str):
        raise DirectoryConfigError(
            422, "secret: the key and the account are both needed"
        )
    try:
        key = serialization.load_pem_private_key(text.encode(), password=None)
    except (TypeError, ValueError, UnsupportedAlgorithm) as exc:
        raise DirectoryConfigError(422, "secret: not a PEM private key") from exc
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < MIN_RSA_BITS:
        raise DirectoryConfigError(
            422, f"secret: an RSA key of at least {MIN_RSA_BITS} bits"
        )
    if key_id is not None and not (isinstance(key_id, str) and KEY_ID_RE.match(key_id)):
        raise DirectoryConfigError(422, "key_id: letters, digits, _ or -")
    return client_id.strip().lower(), text, key_id


def _clean(
    conn: SsoConnection,
    *,
    enabled_: bool,
    client_id: str | None,
    secret: str | None,
    key_id: str | None,
    subject: str | None,
) -> dict[str, Any]:
    if conn.preset not in PROVIDERS:
        raise DirectoryConfigError(
            422,
            "directory_unavailable: the Directory sync reads Microsoft Entra ID "
            "or Google Workspace; this connection uses another provider",
        )
    client_id = (client_id or "").strip() or None
    if secret is not None and not (1 <= len(secret.strip()) <= MAX_SECRET_CHARS):
        raise DirectoryConfigError(422, "secret: 1 to 16384 characters")
    values: dict[str, Any] = {"enabled": enabled_, "key_id": None, "subject": None}
    if conn.preset == "entra":
        if not GUID_RE.match(conn.tenant or ""):
            raise DirectoryConfigError(422, "tenant: the connection names no tenant")
        if not GUID_RE.match(client_id or ""):
            raise DirectoryConfigError(422, "client_id: the app's client id, a GUID")
        if enabled_ and conn.groups_claim != rules.DEFAULT_CLAIM:
            raise DirectoryConfigError(
                422,
                "claim_not_groups: the Directory sync reads group ids, so the "
                "mapping must use the groups claim with group object ids",
            )
        values["client_id"] = client_id.lower()
        values["secret"] = secret.strip() if secret is not None else None
        return values
    if secret is not None:
        client_id, pem, file_key_id = _google_key(secret, client_id)
        values["secret"], key_id = pem, (file_key_id or key_id)
    if not SERVICE_ACCOUNT_RE.match((client_id or "").lower()):
        raise DirectoryConfigError(
            422, "client_id: the service account's address (…gserviceaccount.com)"
        )
    if key_id is not None and not KEY_ID_RE.match(key_id):
        raise DirectoryConfigError(422, "key_id: letters, digits, _ or -")
    subject = (subject or "").strip().lower() or None
    if subject is not None and not ADDRESS_RE.match(subject):
        raise DirectoryConfigError(422, "subject: the address of the admin acted as")
    values.update(client_id=client_id.lower(), key_id=key_id, subject=subject)
    values.setdefault("secret", None)
    return values


def _audit(
    session: Session, conn: SsoConnection, actor: User, action: str, **result
) -> None:
    AgentService().audit_interaction(
        session=session,
        company_id=conn.company_id,
        interaction_id=f"sso-directory:{conn.company_id}",
        agent_id=f"human:{actor.email}",
        action=action,
        details={"company_id": conn.company_id, "connection_id": conn.id},
        result=result,
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def save(
    session: Session,
    conn: SsoConnection,
    actor: User,
    *,
    enabled_: bool,
    client_id: str | None,
    secret: str | None = None,
    key_id: str | None = None,
    subject: str | None = None,
) -> list[str]:
    """Store the configuration; the names of the fields changed. Raises
    ``DirectoryConfigError`` before anything is written. Commits."""
    values = _clean(
        conn,
        enabled_=enabled_,
        client_id=client_id,
        secret=secret,
        key_id=key_id,
        subject=subject,
    )
    if values["secret"] is not None and not crypto.is_encryption_enabled():
        raise DirectoryConfigError(
            409,
            "encryption_required: FERNET_SECRET_KEY is not set, so the "
            "credential cannot be stored",
        )
    sync = row(session, conn)
    created = sync is None
    if created and values["secret"] is None:
        raise DirectoryConfigError(422, "secret: required for a new credential")
    if sync is None:
        sync = SsoDirectorySync(
            company_id=conn.company_id,
            connection_id=conn.id,
            provider=conn.preset,
            client_id=values["client_id"],
            created_by=actor.email,
        )
    before = {f: getattr(sync, f) for f in FIELDS} if not created else {}
    if not created and values["secret"] is None and values["key_id"] is None:
        values["key_id"] = sync.key_id  # the key is kept, and so is its id
    if sync.provider != conn.preset:
        if values["secret"] is None:
            raise DirectoryConfigError(
                422, "secret: the connection's provider changed; store a new one"
            )
        sync.provider = conn.preset
        before["provider"] = None
    for field in FIELDS:
        setattr(sync, field, values[field])
    changed = [f for f in FIELDS if before.get(f, object()) != getattr(sync, f)]
    if values["secret"] is not None:
        sync.secret = crypto.encrypt_value(values["secret"])
        changed.append("secret")
    if "provider" in before:
        changed.append("provider")
    sync.updated_at = _now()
    if enabled_ and (created or "secret" in changed or "client_id" in changed):
        # A new credential starts afresh: no backoff carried over.
        sync.failures, sync.backoff_until = 0, None
    session.add(sync)
    session.flush()
    _audit(
        session,
        conn,
        actor,
        "sso_directory_sync_created" if created else "sso_directory_sync_updated",
        changed=changed,
        provider=sync.provider,
        enabled=sync.enabled,
    )
    session.commit()
    return changed


def delete(session: Session, conn: SsoConnection, actor: User) -> bool:
    """Remove the configuration and its secret (its runs stay). Commits."""
    sync = row(session, conn)
    if sync is None:
        return False
    provider = sync.provider
    session.delete(sync)
    _audit(session, conn, actor, "sso_directory_sync_deleted", provider=provider)
    session.commit()
    return True


def release_guard(
    session: Session, conn: SsoConnection, actor: User
) -> SsoDirectorySync:
    """Let the next run apply removals the guard held. Commits."""
    sync = row(session, conn)
    if sync is None:
        raise DirectoryConfigError(404, "no Directory sync")
    if sync.last_outcome != "held":
        raise DirectoryConfigError(409, "not_held: the last run held nothing")
    sync.guard_released_by, sync.guard_released_at = actor.id, _now()
    sync.backoff_until = None
    session.add(sync)
    _audit(
        session,
        conn,
        actor,
        "sso_directory_sync_guard_released",
        last_reason=sync.last_reason,
    )
    session.commit()
    return sync


def credentials(sync: SsoDirectorySync) -> dict[str, Any]:
    """The decrypted credential, for one run only; ``CredentialUnreadable``."""
    try:
        secret = crypto.decrypt_value(sync.secret or "")
    except crypto.CredentialCryptoError as exc:
        raise CredentialUnreadable("the stored secret cannot be decrypted") from exc
    if not secret:
        raise CredentialUnreadable("no secret is stored")
    return {
        "client_id": sync.client_id,
        "secret": secret,
        "key_id": sync.key_id,
        "subject": sync.subject,
    }


def status(
    sync: SsoDirectorySync | None, conn: SsoConnection, now: datetime | None = None
) -> dict[str, Any]:
    """The state an Owner reads, with its named reason."""
    if sync is None or not sync.enabled:
        return {"state": "off", "reason": None}
    if sync.provider != conn.preset:
        return {"state": "skipped", "reason": "provider_mismatch"}
    if sync.last_run_at is None:
        return {"state": "never_run", "reason": None}
    if sync.last_outcome in ("failed", "held", "skipped"):
        state = {"failed": "failing"}.get(sync.last_outcome, sync.last_outcome)
        return {"state": state, "reason": sync.last_reason}
    last_ok = sync.last_ok_at or sync.created_at
    if (now or _now()) - last_ok > stale_after():
        return {"state": "stale", "reason": "no_successful_run"}
    return {"state": "ok", "reason": None}


def summary(session: Session, conn: SsoConnection) -> dict[str, Any]:
    """What the group mapping page shows of the sync."""
    sync = row(session, conn)
    return {
        "configured": sync is not None,
        "enabled": bool(sync and sync.enabled),
        "last_ok_at": _iso(sync.last_ok_at) if sync else None,
        **status(sync, conn),
    }


def serialize_run(run: SsoDirectorySyncRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "outcome": run.outcome,
        "reason": run.reason,
        "people_read": run.people_read,
        "people_applied": run.people_applied,
        "people_unchanged": run.people_unchanged,
        "people_skipped": run.people_skipped,
        "people_absent": run.people_absent,
        "memberships_added": run.memberships_added,
        "memberships_removed": run.memberships_removed,
        "removals_held": run.removals_held,
        "requests": run.requests,
        "retry_after_seconds": run.retry_after_seconds,
    }


def view(session: Session, conn: SsoConnection) -> dict[str, Any]:
    """The Owner's page: the configuration (never the secret), the state, the
    last runs and the least-privileged setup the provider needs."""
    sync = row(session, conn)
    runs = session.exec(
        select(SsoDirectorySyncRun)
        .where(SsoDirectorySyncRun.connection_id == conn.id)
        .order_by(SsoDirectorySyncRun.id.desc())
        .limit(RUNS_SHOWN)
    ).all()
    every = interval()
    return {
        "connection_id": conn.id,
        "preset": conn.preset,
        "available": conn.preset in PROVIDERS,
        "setup": SETUP.get(conn.preset),
        "interval_minutes": int(every.total_seconds() // 60) if every else 0,
        "config": None
        if sync is None
        else {
            "provider": sync.provider,
            "enabled": sync.enabled,
            "client_id": sync.client_id,
            "has_secret": bool(sync.secret),
            "key_id": sync.key_id,
            "subject": sync.subject,
            "created_by": sync.created_by,
            "updated_at": _iso(sync.updated_at),
            "last_run_at": _iso(sync.last_run_at),
            "last_ok_at": _iso(sync.last_ok_at),
            "failures": sync.failures,
            "backoff_until": _iso(sync.backoff_until),
            "guard_released_at": _iso(sync.guard_released_at),
        },
        "status": status(sync, conn),
        "runs": [serialize_run(r) for r in runs],
    }
