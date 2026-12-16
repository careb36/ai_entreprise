"""An anchor's statement and its proof, as an auditor takes them away (issues #542, #872).

``docs/archive/design/AUDIT_ANCHORS.md``, Verifying outside the factory.
``export`` is what ``GET /v1/audit/anchors/{id}/export`` returns and what the
documentation pack's audit-trail extract embeds for each anchor: the
statement the backend rebuilds from the anchor's row, and the proof exactly as
the outside returned it (the RFC 3161 token and the pinned certificate, the
customer's signature and registered public key, the signed tag's bytes, the
webhook's answer). Nothing here is computed in the proof's place.
"""

from __future__ import annotations

from typing import Any

from models import AuditAnchor
from sqlmodel import Session

from services.platform import audit_anchors


def export(session: Session, anchor: AuditAnchor) -> dict[str, Any]:
    """The anchor's statement and its proof, to verify outside the factory.

    The token, certificate, signature and tag bytes are what the outside
    returned, kept as received; the public key is the customer's registered
    one. An auditor should still take the authority's certificate and the
    customer's key from their own records, not from this export.
    """
    receipt = anchor.receipt or {}
    public_key = None
    settings = audit_anchors.settings_for(session, anchor.company_id)
    for entry in (settings.customer_keys if settings else None) or []:
        if entry.get("fingerprint") == (
            anchor.key_fingerprint or receipt.get("verified_by")
        ):
            public_key = entry.get("public_key")
    return {
        "id": anchor.id,
        "kind": anchor.kind,
        "seq": anchor.chain_seq,
        "chain_hash": anchor.chain_hash,
        "status": anchor.status,
        "statement": audit_anchors.anchor_statement(anchor).decode("utf-8"),
        "token": receipt.get("token"),
        "tsa_cert_pem": receipt.get("tsa_cert_pem"),
        "signature": receipt.get("signature"),
        "public_key": public_key,
        "receipt_body": receipt.get("body"),
        # git_tag: the tag object's bytes; git cat-file tag <id> gives the same.
        "tag": receipt.get("tag"),
        "tag_object_id": receipt.get("object_id"),
        "tag_object_format": receipt.get("object_format"),
        "tag_object_b64": receipt.get("raw_b64"),
    }
