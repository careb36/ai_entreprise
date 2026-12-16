"""Chain checkpoints: where a company's live audit chain starts once older rows are archived (issue #872).

``docs/archive/design/AUDIT_ANCHORS.md``, Chain checkpoints. Archiving
(``docs/OPERATIONS.md``, Archiving the audit chain) used to keep every live
row, because removing the oldest ones reads as a gap from row 1 and as
``row_missing`` for every anchor below. A checkpoint records an anchored head
as the point the live chain starts from, so the rows up to it can leave the
table and verification still holds end to end: the archive verifies up to the
anchored hash, and the first live row links to it (``audit_chain``).

The hash is never the factory's word (``docs/POSITIONING.md``): ``create``
takes the sequence number and hash from an anchor whose proof verifies with a
key the factory does not hold (an RFC 3161 token, a customer signature, a
signed git tag; never a webhook's claim), only when the chain is intact up to
the head, that anchor still matches its row and as many distinct authorities
as the Owner's quorum cover it. ``describe`` checks the anchor again on every
read, so a checkpoint whose anchor stops verifying breaks the chain
(``checkpoint_unverified``).

Checkpoints are append-only and increasing; making one is the Owner's, in
person, and an audit row (the router).
"""

from __future__ import annotations

import hmac
from typing import Any

import audit_chain
from models import AuditAnchor, AuditChainCheckpoint, AuditLog
from sqlmodel import Session, func, select

from services.platform import audit_anchors


class InvalidCheckpoint(ValueError):
    """The checkpoint asked for cannot be made; the message says why."""


def _problem(
    session: Session, checkpoint: AuditChainCheckpoint, anchor: AuditAnchor | None
) -> str | None:
    """Why the checkpoint's anchor no longer vouches for it, or None."""
    if anchor is None or anchor.company_id != checkpoint.company_id:
        return "anchor_missing"
    if anchor.chain_seq != checkpoint.chain_seq or not hmac.compare_digest(
        anchor.chain_hash, checkpoint.chain_hash
    ):
        return "anchor_mismatch"
    keys = audit_anchors.keys_for(
        audit_anchors.settings_for(session, checkpoint.company_id), active_only=False
    )
    state, reason = audit_anchors.check(
        anchor, {checkpoint.chain_seq: checkpoint.chain_hash}, keys
    )
    if state != "verified":
        return reason or state
    if audit_anchors.authority(anchor) != checkpoint.authority:
        return "authority_changed"
    return None


def describe(session: Session, checkpoint: AuditChainCheckpoint) -> dict[str, Any]:
    """The checkpoint, with whether its anchor still verifies now."""
    anchor = session.get(AuditAnchor, checkpoint.anchor_id)
    problem = _problem(session, checkpoint, anchor)
    return {
        "id": checkpoint.id,
        "seq": checkpoint.chain_seq,
        "chain_hash": checkpoint.chain_hash,
        "anchor_id": checkpoint.anchor_id,
        "anchor_kind": anchor.kind if anchor is not None else None,
        "authority": checkpoint.authority,
        "verified_rows": checkpoint.verified_rows,
        "created_by": checkpoint.created_by,
        "created_at": audit_anchors.as_utc(checkpoint.created_at).isoformat(),
        "state": "unverified" if problem else "verified",
        "problem": problem,
    }


def listing(session: Session, company_id: int) -> list[dict[str, Any]]:
    """Every checkpoint of the company, oldest first."""
    rows = session.exec(
        select(AuditChainCheckpoint)
        .where(AuditChainCheckpoint.company_id == company_id)
        .order_by(AuditChainCheckpoint.chain_seq)  # type: ignore[arg-type]
    ).all()
    return [describe(session, row) for row in rows]


def create(
    session: Session, company_id: int, anchor_id: int, created_by: str
) -> AuditChainCheckpoint:
    """A checkpoint at *anchor_id*'s head, once everything above holds; flushed, the caller commits."""
    anchor = session.get(AuditAnchor, anchor_id)
    if anchor is None or anchor.company_id != company_id:
        raise InvalidCheckpoint("anchor_id: no such anchor")
    previous = audit_chain.latest_checkpoint(session, company_id)
    if previous is not None and anchor.chain_seq <= previous.chain_seq:
        raise InvalidCheckpoint("anchor_id: at or before the latest checkpoint")
    if audit_chain.verify_chain(session, company_id)["status"] != "intact":
        raise InvalidCheckpoint("chain: not intact; a broken chain is an incident")
    stored = session.exec(
        select(AuditLog.chain_hash)
        .where(AuditLog.company_id == company_id)
        .where(AuditLog.chain_seq == anchor.chain_seq)
    ).first()
    if stored is None or not hmac.compare_digest(stored, anchor.chain_hash):
        raise InvalidCheckpoint("anchor_id: the chain's row at its number differs")
    keys = audit_anchors.keys_for(
        audit_anchors.settings_for(session, company_id), active_only=False
    )
    state, reason = audit_anchors.check(anchor, {anchor.chain_seq: stored}, keys)
    if state != "verified":
        raise InvalidCheckpoint(
            "anchor_id: not verified with a key the factory does not hold "
            f"({reason or state})"
        )
    report = audit_anchors.coverage(session, company_id)
    if report["failures"]:
        raise InvalidCheckpoint("anchors: an anchor no longer matches the chain")
    if report["verified_through"] < anchor.chain_seq:
        raise InvalidCheckpoint(
            f"anchor_id: fewer than {report['quorum']} authorities verify this head"
        )
    since = previous.chain_seq if previous is not None else 0
    verified_rows = session.exec(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.company_id == company_id)
        .where(AuditLog.chain_seq > since)  # type: ignore[operator]
        .where(AuditLog.chain_seq <= anchor.chain_seq)  # type: ignore[operator]
    ).one()
    checkpoint = AuditChainCheckpoint(
        company_id=company_id,
        chain_seq=anchor.chain_seq,
        chain_hash=anchor.chain_hash,
        anchor_id=anchor.id,
        authority=audit_anchors.authority(anchor),
        verified_rows=int(verified_rows),
        created_by=created_by,
    )
    session.add(checkpoint)
    session.flush()
    return checkpoint
