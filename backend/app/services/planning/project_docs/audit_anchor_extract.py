"""The audit-trail extract's anchors: coverage of the rows it shows and every anchor with its export (issue #872).

``docs/archive/design/AUDIT_ANCHORS.md``, The documentation pack's extract.
An auditor reading ``audit_trail.md`` should be able to check it without the
product: which anchors cover the rows it shows, and the proofs to verify those
anchors with ``openssl`` or ``git``. Pure, from ``audit_chain_observed``
(``collect_audit``), which is shown and never an input of a digest: anchors
are added on the Owner's cadence, so they move between compiles.

- **Coverage of the range shown**: the coverage's segments cut to the rows
  the extract shows (the rows the audit documents cite, else the whole chain),
  each with its strength (verified by the quorum of distinct authorities,
  verified by fewer, or a webhook's claim) and the authorities behind it, the
  part of the range nothing covers, and the checkpoint the live chain starts
  from.
- **Every anchor** (the newest ``collect_audit.MAX_ANCHORS``) with the sha256
  of its statement, so an export fetched later, or the customer's own copy,
  is tied to this list.
- **The exports**: the newest verified anchor of each authority (an anchor at
  ``n`` covers rows ``1..n``, so it covers the range if anything does), the
  newest claim, the checkpoint's anchor and every anchor that no longer
  matches: the statement and its proof as the outside returned it, base64
  wrapped at 76 characters (RFC 2045), each in a fenced block.

The proofs come from the authority, the customer's key or the customer's
repository; nothing printed here is a hash the factory computed in their place.
"""

from __future__ import annotations

import re
from typing import Any

from services.planning.project_docs import collect_audit
from services.planning.project_docs.audit_refs import known, short
from services.planning.project_docs.layout import missing_line
from services.planning.project_docs.sanitize import md_id, md_inline

WRAP = 76
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
PROOF_FIELDS = (
    "token",
    "signature",
    "tag_object_b64",
    "tsa_cert_pem",
    "public_key",
)


def range_of(cited: list[dict[str, Any]], seen: dict[str, Any]) -> tuple[int, int]:
    """The sequence numbers the extract shows: its cited rows, else the whole chain."""
    seqs = [r["seq"] for r in cited if isinstance(r.get("seq"), int)]
    if seqs:
        return min(seqs), max(seqs)
    head = (seen.get("head") or {}).get("seq") or 0
    return (1, int(head)) if head else (0, 0)


def clip(seen: dict[str, Any], lo: int, hi: int) -> dict[str, Any]:
    """The coverage of rows *lo* to *hi*: its segments, what nothing covers, the checkpoint."""
    segments = [
        {
            "from": max(int(s["from"]), lo),
            "to": min(int(s["to"]), hi),
            "strength": s.get("strength"),
            "authorities": list(s.get("authorities") or []),
        }
        for s in seen.get("segments") or []
        if int(s["to"]) >= lo and int(s["from"]) <= hi
    ]
    covered = int(seen.get("covered_through") or 0)
    uncovered = (
        {"from": max(lo, covered + 1), "to": hi} if hi and covered < hi else None
    )
    return {
        "from": lo,
        "to": hi,
        "segments": segments,
        "uncovered": uncovered,
        "verified_through": int(seen.get("verified_through") or 0),
        "quorum": int(seen.get("quorum") or 1),
        "authorities": list(seen.get("authorities") or []),
        "checkpoint": seen.get("checkpoint"),
    }


def _sha(value: Any) -> str:
    text = str(value or "")
    return f"`{text}`" if _SHA256.match(text) else "-"


def _wrapped(value: str) -> list[str]:
    return [value[i : i + WRAP] for i in range(0, len(value), WRAP)] or [""]


def _fence(lang: str, lines: list[str]) -> list[str]:
    return [f"```{lang}", *lines, "```"]


def _coverage_lines(tr: Any, lang: str, range_cov: dict[str, Any]) -> list[str]:
    lo, hi = range_cov["from"], range_cov["to"]
    body = [tr("audit.trail.range_heading"), ""]
    if not hi:
        return [*body, missing_line(lang, tr("audit.trail.range_none")), ""]
    authorities = ", ".join(md_inline(a, 80) for a in range_cov["authorities"])
    body += [
        tr(
            "audit.trail.range",
            lo=lo,
            hi=hi,
            quorum=range_cov["quorum"],
            authorities=authorities or tr("dash_none"),
        ),
        "",
    ]
    if range_cov["segments"]:
        body += [tr("audit.trail.range_header"), "|---|---|---|---|"]
        for s in range_cov["segments"]:
            names = ", ".join(md_inline(a, 80) for a in s["authorities"]) or "-"
            strength = known(tr, "audit.strength", s["strength"])
            body.append(f"| {s['from']} | {s['to']} | {strength} | {names} |")
        body.append("")
    if range_cov["uncovered"]:
        gap = range_cov["uncovered"]
        body += [tr("audit.trail.range_uncovered", lo=gap["from"], hi=gap["to"]), ""]
    checkpoint = range_cov["checkpoint"]
    if checkpoint:
        body += [
            tr(
                "audit.trail.checkpoint",
                seq=md_id(checkpoint.get("seq")),
                hash=short(checkpoint.get("chain_hash")),
                anchor=md_id(checkpoint.get("anchor_id")),
                archived=checkpoint.get("archived_through") or 0,
            ),
            "",
        ]
    return body


def _list_lines(tr: Any, lang: str, seen: dict[str, Any]) -> list[str]:
    rows = seen.get("anchor_rows") or []
    body = [tr("audit.trail.list_heading"), ""]
    if not rows:
        return [*body, missing_line(lang, tr("audit.trail.no_anchor")), ""]
    body += [
        tr(
            "audit.trail.list_note",
            shown=len(rows),
            total=seen.get("anchor_total") or len(rows),
        ),
        "",
        tr("audit.trail.list_header"),
        "|---|---|---|---|---|---|---|",
    ]
    for a in rows:
        where = tr(
            "audit.trail.exported_here"
            if a.get("exported")
            else "audit.trail.exported_route"
        )
        body.append(
            f"| {md_id(a.get('id'))} | {md_inline(a.get('kind'), 20)} | {md_id(a.get('seq'))} "
            f"| {known(tr, 'audit.state', a.get('state'))} | {md_inline(a.get('authority') or '-', 80)} "
            f"| {_sha(a.get('statement_sha256'))} | {where} |"
        )
    return [*body, ""]


def _export_lines(tr: Any, export: dict[str, Any]) -> list[str]:
    body = [
        tr(
            "audit.trail.export_heading",
            id=md_id(export.get("id")),
            kind=md_inline(export.get("kind"), 20),
            seq=md_id(export.get("seq")),
        ),
        "",
        tr("audit.trail.export_statement"),
        "",
        *_fence("json", [str(export.get("statement") or "")]),
        "",
    ]
    if export.get("tag"):
        body += [tr("audit.trail.export_tag", tag=md_inline(export["tag"], 40)), ""]
    for name in PROOF_FIELDS:
        value = export.get(name)
        if not value:
            continue
        lines = (
            value.strip().splitlines()
            if name.endswith(("pem", "key"))
            else _wrapped(value)
        )
        body += [tr(f"audit.trail.export_{name}"), "", *_fence("text", lines), ""]
    return body


def section(
    snapshot: dict[str, Any], cited: list[dict[str, Any]], tr: Any, lang: str
) -> tuple[list[str], dict[str, Any]]:
    """The extract's anchors section and the same records as data (no language)."""
    seen = snapshot.get(collect_audit.OBSERVED) or {}
    lo, hi = range_of(cited, seen)
    range_cov = clip(seen, lo, hi)
    body = _coverage_lines(tr, lang, range_cov) + _list_lines(tr, lang, seen)
    exports = list(seen.get("exports") or [])
    body += [tr("audit.trail.exports_heading"), ""]
    if exports:
        body += [tr("audit.trail.exports_note"), ""]
        for export in exports:
            body += _export_lines(tr, export)
    else:
        body += [missing_line(lang, tr("audit.trail.no_export")), ""]
    data = {
        "coverage": range_cov,
        "anchors": list(seen.get("anchor_rows") or []),
        "exports": exports,
    }
    return body, data
