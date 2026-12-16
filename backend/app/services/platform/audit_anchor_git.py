"""The ``git_tag`` anchor's request to the daemon and what it answered (issue #830).

``docs/archive/design/AUDIT_ANCHORS.md``, the signed git tag. ``request``
builds the ``workspace.git.tag`` payload for the company's head; ``record``
stores the daemon's answer as one anchor row, ``verified`` only once the
backend rebuilt the tag from its bytes and checked its signature with a
registered key (``audit_git_tag.verify``). Reached through
``audit_anchors.git_tag_request`` and ``audit_anchors.record_git_tag``, the
platform's interface.
"""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from typing import Any

from models import AuditAnchor
from sqlmodel import Session

from services.platform import audit_anchors, audit_git_tag


def request(
    session: Session, company_id: int, workspace_root: str
) -> tuple[tuple[int, str], datetime, dict[str, Any]] | None:
    """The head to anchor with a git tag, its time and the daemon's request; None when there is none to take."""
    at = audit_anchors.head(session, company_id)
    if (
        at is None
        or audit_anchors.existing(session, company_id, "git_tag", at[0]) is not None
    ):
        return None
    anchored_at = audit_anchors.as_utc(datetime.now(UTC))
    data = audit_anchors.statement(company_id, at[0], at[1], anchored_at)
    payload = {
        "workspace_root": workspace_root,
        "tag": audit_git_tag.tag_name(at[0]),
        "statement": data.decode("utf-8"),
    }
    return at, anchored_at, payload


def record(
    session: Session,
    company_id: int,
    at: tuple[int, str],
    anchored_at: datetime,
    reply: dict[str, Any] | None,
    *,
    problem: str | None = None,
    reason: str = "sprint_close",
) -> AuditAnchor | None:
    """Record what the daemon answered to ``workspace.git.tag``; the caller commits.

    The anchor is ``verified`` only once the tag's bytes, rebuilt here, are a
    tag ``fabrique/audit/<seq>`` whose message is the statement and whose SSH
    signature verifies with an active registered key, and the id git gave it
    is the one recomputed from those bytes. Anything else is ``failed`` with
    the reason (``not_configured``, a refusal, a daemon that did not answer, a
    signature that does not verify), shown as undelivered: it covers nothing.
    ``conflict`` and ``behind`` keep the tag the repository already holds, if
    one came back, and ``check`` reports them as a mismatch: the repository
    holds a signed head the chain does not have.
    """
    seq, chain_hash = at
    fields: dict[str, Any] = {"status": "failed", "error": problem}
    reply = reply if isinstance(reply, dict) else {}
    if problem is None and (reply.get("ok") is not True or not reply.get("raw_b64")):
        outcome = str(reply.get("outcome") or "no_answer")
        fields["error"] = (
            f"{outcome}: {reply.get('reason') or _NO_TAG.get(outcome, 'no tag came back')}"
        )
        if reply.get("raw_b64"):
            fields["receipt"] = {
                "outcome": outcome,
                "raw_b64": str(reply["raw_b64"])[:24_000],
            }
    elif problem is None:
        keys = audit_anchors.keys_for(
            audit_anchors.settings_for(session, company_id), active_only=True
        )
        data = audit_anchors.statement(company_id, seq, chain_hash, anchored_at)
        object_format = str(reply.get("object_format") or "sha1")
        try:
            raw = base64.b64decode(str(reply["raw_b64"]), validate=True)
            oid, fingerprint, tag = audit_git_tag.verify(
                raw, object_format, seq, data, keys
            )
            if reply.get("object_id") != oid:
                raise audit_git_tag.GitTagError(
                    "tag_invalid: the daemon's object id is not the bytes' id"
                )
        except (audit_git_tag.GitTagError, ValueError, binascii.Error) as exc:
            fields["error"] = audit_anchors._tag_problem(exc)
        else:
            fields = {
                "status": "verified",
                "error": None,
                "external_ref": f"git-tag:{oid}",
                "key_fingerprint": fingerprint,
                "receipt": {
                    "raw_b64": base64.b64encode(raw).decode(),
                    "object_id": oid,
                    "object_format": object_format,
                    "tag": tag.name,
                    "target": tag.target,
                    "outcome": reply.get("outcome"),
                },
            }
    if fields.get("error"):
        fields["error"] = str(fields["error"])[:300]
    return audit_anchors.create(
        session,
        company_id,
        "git_tag",
        at,
        reason=reason,
        requested_by="workspace-daemon",
        anchored_at=anchored_at,
        **fields,
    )


_NO_TAG = {
    "conflict": "the repository holds this tag with another statement",
    "behind": "the repository holds a tag with a higher number",
}
