"""The Owner's settings for a company's audit anchors (issue #542).

``docs/archive/design/AUDIT_ANCHORS.md``. What may be changed, and the checks each
value passes before it is stored:

- ``enabled`` and ``cadence_minutes`` (15 to 1440): whether heads are anchored
  on a schedule, and how often.
- ``publish_webhook``: post each head to the company's notification webhook
  (``webhooks.py``: the same URL, secret, signature and address check).
- ``tsa_url`` and ``tsa_cert_pem``: the RFC 3161 authority and its
  certificate, the trust anchor for its tokens. The URL may be http or https
  (a token is signed by the authority, so the transport adds nothing to it)
  and passes the webhook's address check; the certificate must be a
  time-stamping one.
- ``add_public_key`` and ``retire_fingerprint``: the customer's Ed25519 or
  ECDSA P-256 keys (PEM or an OpenSSH line). A retired key stays, so the
  anchors it signed still verify.
- ``add_tsa_authority`` (``{"url", "cert_pem"}``) and ``retire_tsa_authority``
  (its certificate's sha256): more RFC 3161 authorities beside ``tsa_url``,
  each anchoring every head, checked as ``tsa_url`` is; a retired one takes no
  new anchors and its tokens still verify (issue #872).
- ``quorum`` (1 to 5): how many distinct authorities (a TSA certificate, a
  customer key) must verify a head before the coverage counts it verified;
  no more than the active authorities, so it can be met.
- ``git_tag``: sign a tag ``fabrique/audit/<seq>`` in the project's
  repository at each sprint close (``services/release/audit_tag.py``). Turning
  it on needs an active key: the SSH public key the customer's git signs with.

Nothing here is secret: a public key and a certificate are public.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import ExtendedKeyUsageOID
from models import AuditAnchorSettings
from sqlmodel import Session

from services.contracts import refusals
from services.integrations import webhooks
from services.platform import audit_anchors, rfc3161

MIN_CADENCE, MAX_CADENCE = 15, 1440
MAX_ACTIVE_KEYS = 5
MAX_PEM_CHARS = 16_000
MAX_AUTHORITIES = 5
MAX_QUORUM = 5


class InvalidAnchorSettings(ValueError):
    """The settings asked for cannot be saved; the message says why."""


def get(session: Session, company_id: int) -> AuditAnchorSettings | None:
    return audit_anchors.settings_for(session, company_id)


def cert_sha256(pem: str) -> str:
    return rfc3161.load_certificate(pem).fingerprint(hashes.SHA256()).hex()


def authorities(row: AuditAnchorSettings | None) -> list[dict[str, str]]:
    """The active RFC 3161 authorities, ``tsa_url`` first: url, certificate, fingerprint."""
    found = []
    if row is not None and row.tsa_url and row.tsa_cert_pem:
        found.append({"url": row.tsa_url, "cert_pem": row.tsa_cert_pem})
    for entry in (row.tsa_authorities if row else None) or []:
        if not entry.get("retired_at") and entry.get("url") and entry.get("cert_pem"):
            found.append({"url": entry["url"], "cert_pem": entry["cert_pem"]})
    for entry in found:
        entry["fingerprint"] = f"tsa:{cert_sha256(entry['cert_pem'])}"
    return found


def describe(session: Session, company_id: int) -> dict[str, Any]:
    row = get(session, company_id)
    hook = webhooks.get(session, company_id)
    primary_sha256 = None
    if row is not None and row.tsa_cert_pem:
        primary_sha256 = cert_sha256(row.tsa_cert_pem)
    return {
        "company_id": company_id,
        "enabled": bool(row and row.enabled),
        "cadence_minutes": row.cadence_minutes if row else 60,
        "publish_webhook": bool(row and row.publish_webhook),
        "webhook_configured": bool(hook and hook.enabled),
        "tsa_url": row.tsa_url if row else None,
        "tsa_cert_sha256": primary_sha256,
        "tsa_authorities": [
            {k: entry.get(k) for k in ("url", "cert_sha256", "added_at", "retired_at")}
            for entry in ((row.tsa_authorities if row else None) or [])
        ],
        "quorum": row.quorum if row else 1,
        "customer_keys": [
            {
                k: entry.get(k)
                for k in ("fingerprint", "public_key", "added_at", "retired_at")
            }
            for entry in ((row.customer_keys if row else None) or [])
        ],
        "git_tag": bool(row and row.git_tag),
        "coverage_alert": row.coverage_alert if row else None,
        "coverage_alert_at": row.coverage_alert_at if row else None,
        "kinds": list(audit_anchors.KINDS),
        "designed_not_built": list(audit_anchors.DESIGNED_KINDS),
        "updated_by": row.updated_by if row else None,
        "updated_at": row.updated_at if row else None,
    }


def _check_cert(pem: str) -> str:
    pem = pem.strip()
    if len(pem) > MAX_PEM_CHARS:
        raise InvalidAnchorSettings(refusals.say("certificate_too_long"))
    try:
        cert = rfc3161.load_certificate(pem)
        usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except (rfc3161.TimestampError, x509.ExtensionNotFound) as exc:
        raise InvalidAnchorSettings(refusals.say("certificate_not_pem")) from exc
    if ExtendedKeyUsageOID.TIME_STAMPING not in usage:
        raise InvalidAnchorSettings(refusals.say("certificate_wrong_use"))
    return pem


def _authorities(
    row: AuditAnchorSettings, changes: dict[str, Any]
) -> list[dict[str, Any]]:
    """The extra authorities after ``add_tsa_authority`` and ``retire_tsa_authority``."""
    entries = [dict(entry) for entry in (row.tsa_authorities or [])]
    added = changes.get("add_tsa_authority")
    if added:
        if not isinstance(added, dict):
            raise InvalidAnchorSettings("add_tsa_authority: {url, cert_pem}")
        try:
            url = webhooks.check_url(
                str(added.get("url") or "").strip(), schemes=("https", "http")
            )
        except webhooks.InvalidWebhook as exc:
            raise InvalidAnchorSettings(
                refusals.say("authority_problem", problem=refusals.of(exc))
            ) from exc
        pem = _check_cert(str(added.get("cert_pem") or ""))
        sha = cert_sha256(pem)
        if f"tsa:{sha}" in {a["fingerprint"] for a in authorities(row)} or any(
            e.get("cert_sha256") == sha for e in entries
        ):
            raise InvalidAnchorSettings(refusals.say("authority_registered"))
        if len(authorities(row)) >= MAX_AUTHORITIES:
            raise InvalidAnchorSettings(
                refusals.say("authority_limit", limit=MAX_AUTHORITIES)
            )
        entries.append(
            {
                "url": url,
                "cert_pem": pem,
                "cert_sha256": sha,
                "added_at": datetime.now(UTC).isoformat(),
                "retired_at": None,
            }
        )
    retired = changes.get("retire_tsa_authority")
    if retired:
        target = next((e for e in entries if e.get("cert_sha256") == retired), None)
        if target is None:
            raise InvalidAnchorSettings(refusals.say("authority_not_found"))
        target["retired_at"] = target.get("retired_at") or datetime.now(UTC).isoformat()
    return entries


def save(
    session: Session, company_id: int, changes: dict[str, Any], updated_by: str
) -> AuditAnchorSettings:
    """Apply *changes* (only the keys given) to the company's settings; commits."""
    row = get(session, company_id) or AuditAnchorSettings(company_id=company_id)
    if "enabled" in changes:
        row.enabled = bool(changes["enabled"])
    if "publish_webhook" in changes:
        row.publish_webhook = bool(changes["publish_webhook"])
    if "cadence_minutes" in changes:
        cadence = changes["cadence_minutes"]
        if not isinstance(cadence, int) or not MIN_CADENCE <= cadence <= MAX_CADENCE:
            raise InvalidAnchorSettings(
                refusals.say(
                    "field_between",
                    field="cadence_minutes",
                    minimum=MIN_CADENCE,
                    maximum=MAX_CADENCE,
                )
            )
        row.cadence_minutes = cadence
    if "tsa_url" in changes:
        url = (changes["tsa_url"] or "").strip()
        try:
            row.tsa_url = (
                webhooks.check_url(url, schemes=("https", "http"), field="tsa_url")
                if url
                else None
            )
        except webhooks.InvalidWebhook as exc:
            raise InvalidAnchorSettings(refusals.of(exc)) from exc
    if "tsa_cert_pem" in changes:
        pem = (changes["tsa_cert_pem"] or "").strip()
        row.tsa_cert_pem = _check_cert(pem) if pem else None
    if row.tsa_url and not row.tsa_cert_pem:
        raise InvalidAnchorSettings(refusals.say("certificate_missing"))

    keys = [dict(entry) for entry in (row.customer_keys or [])]
    now = datetime.now(UTC).isoformat()
    if changes.get("add_public_key"):
        try:
            fingerprint, pem = audit_anchors.parse_public_key(changes["add_public_key"])
        except audit_anchors.InvalidAnchor as exc:
            raise InvalidAnchorSettings(refusals.of(exc)) from exc
        if any(entry["fingerprint"] == fingerprint for entry in keys):
            raise InvalidAnchorSettings(refusals.say("anchor_key_registered"))
        if sum(1 for entry in keys if not entry.get("retired_at")) >= MAX_ACTIVE_KEYS:
            raise InvalidAnchorSettings(
                refusals.say("anchor_key_limit", limit=MAX_ACTIVE_KEYS)
            )
        keys.append(
            {
                "fingerprint": fingerprint,
                "public_key": pem,
                "added_at": now,
                "retired_at": None,
            }
        )
    if changes.get("retire_fingerprint"):
        target = next(
            (e for e in keys if e["fingerprint"] == changes["retire_fingerprint"]), None
        )
        if target is None:
            raise InvalidAnchorSettings(refusals.say("anchor_key_not_found"))
        target["retired_at"] = target.get("retired_at") or now
    row.tsa_authorities = _authorities(row, changes)
    if "git_tag" in changes:
        row.git_tag = bool(changes["git_tag"])
        if row.git_tag and not any(not entry.get("retired_at") for entry in keys):
            raise InvalidAnchorSettings(refusals.say("anchor_tag_needs_key"))
    row.customer_keys = keys
    if "quorum" in changes:
        quorum = changes["quorum"]
        if not isinstance(quorum, int) or not 1 <= quorum <= MAX_QUORUM:
            raise InvalidAnchorSettings(refusals.say("quorum_range", limit=MAX_QUORUM))
        row.quorum = quorum
    active = len(authorities(row)) + sum(1 for k in keys if not k.get("retired_at"))
    if (row.quorum or 1) > max(1, active):
        raise InvalidAnchorSettings(
            refusals.say("quorum_unreachable", quorum=row.quorum, active=active)
        )
    row.updated_by = updated_by
    row.updated_at = datetime.now(UTC)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row
