"""What the ten audit-ready documents share (issue #697): their framework note,
the references to the records they add, and the codes they show.

The ten documents are the ones the Owner's structural summary of
*Information Technology Control and Audit* (A. R. Otero, 5th ed., CRC Press,
2019) names, written in our own words; the book's text is not stored or
used. Where a document maps to PCI DSS v4.0.1, requirements are cited by
number only: their text belongs to PCI SSC and is not reproduced.

Every reference carries a digest the backend computed or observed: an audit
row's chain hash, a record's canonical JSON (``refs.digest``) or the
``sha256`` the collector computed over an entry. Who did something is a code
(``collect_access``), shown here in the pack's language.

Pure; no I/O.
"""

from __future__ import annotations

from typing import Any

from services.planning.project_docs import texts
from services.planning.project_docs.control_docs import cell, date
from services.planning.project_docs.refs import Sources, digest, ref
from services.planning.project_docs.sanitize import md_id

MAX_MARKS = 5
LOOP_DOC = "docs/SPRINT_LOOP.md"
# Where each factory rule a document cites is stated.
DAEMON_DOC = "docs/contexts/workspace.md"
PROXY_DOC = "docs/contexts/models.md"


def framework(tr: Any, pci: str = "") -> str:
    """The note under a document's title: what it is after, and its PCI DSS numbers."""
    note = tr("audit.framework")
    return f"{note} {tr('audit.pci', refs=pci)}" if pci else note


def known(tr: Any, prefix: str, value: Any, limit: int = 40) -> str:
    """A fixed value in the pack's language when it has a text, else as recorded."""
    key = f"{prefix}.{value}"
    return tr(key) if key in texts.TEXTS["en"] else cell(value, limit)


def by(tr: Any, code: Any) -> str:
    """Who, from a code: a company role now, a former member, an agent, no account."""
    return known(tr, "audit.by", code)


def short(value: Any) -> str:
    """A commit or a digest cut to twelve characters, without its prefix
    (``hmac-sha256:``, ``unsigned:``)."""
    text = str(value or "").rsplit(":", 1)[-1]
    return f"`{md_id(text[:12])}`" if text else "-"


def row_ref(row: dict[str, Any], tr: Any) -> dict[str, Any]:
    """An audit row, by its sequence number in the chain (else its id)."""
    seq = row.get("seq")
    return ref(
        "audit_row",
        seq if seq is not None else f"id {row.get('audit_log_id')}",
        sha256=row.get("chain_hash"),
        label=str(row.get("action") or "")[:60],
    )


def approval_ref(approval: dict[str, Any], tr: Any) -> dict[str, Any]:
    """An approval by its subject (``specification-3``), with its entry's sha256."""
    ident = f"{approval.get('subject_kind')}-{approval.get('subject_id')}".replace(
        "_", "-"
    )
    return ref(
        "approval",
        ident,
        sha256=approval.get("sha256") or digest(approval),
        label=known(tr, "audit.action", approval.get("action")),
    )


def entry_ref(kind: str, entry: dict[str, Any], label: str = "") -> dict[str, Any]:
    """A collected entry by its id, with the sha256 the collector computed."""
    return ref(
        kind,
        entry.get("id"),
        sha256=entry.get("sha256") or digest(entry),
        label=label,
    )


def snapshot_ref(kind: str, ident: str, value: Any, label: str) -> dict[str, Any]:
    """A part of the snapshot as a whole, with the digest of exactly that part."""
    return ref(kind, ident, sha256=digest(value), label=label)


def marks(src: Sources, refs: list[dict[str, Any]]) -> str:
    """At most ``MAX_MARKS`` citations, with how many more were left out."""
    if not refs:
        return ""
    more = f" (+{len(refs) - MAX_MARKS})" if len(refs) > MAX_MARKS else ""
    return src.cite(*refs[:MAX_MARKS]) + more


def when(value: Any) -> str:
    return date(value)
