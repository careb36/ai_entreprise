"""Reading what the audit-ready documents read into the snapshot (``collect``, issue #697).

``entries`` adds every key the ten documents read beyond the rest of the
snapshot: ``access`` and ``sod`` (``collect_access``), and here:

- ``audit_chain`` (an input of the control matrix and the audit-trail
  extract): what the verification of the company's audit chain
  (``audit_chain.verify_chain``) says that an appended row cannot change:
  whether it is broken and its first break, whether a key is configured to
  check it, whether anchoring is on, the anchors that no longer match and the
  kinds of anchor the backend verified. Compiling, approving or writing the
  pack appends rows, so nothing that grows with the chain is here (the first
  compile of a company is its chain's first row: ``empty`` becoming
  ``intact`` must not make a document stale).
- ``audit_chain_observed`` (shown, never an input of any digest, like
  ``code_graph_observed_at``): the status, the keyed mode, every break, the
  number of rows, the head, the anchors' coverage, and each action logged
  with the sequence number it first appears at and its rows (the pack's own
  ``documentation_pack_*`` rows left out), as verified when the pack was
  compiled. Appended rows move them.
- ``sdlc``: per verification (bounded, newest kept), the outcome the
  Verifier recorded for the tests it ran and for each scan (``SDLC_CHECKS``),
  the number of findings each scan listed, the task it was for and the run's
  artifact digest. Fixed outcomes and counts only, never an observation's
  text (it quotes a tool's output).
- ``audit_seq``: the chain sequence number of each audit row the transition
  set cites (integration, publication, merge, review, undo), so the change
  report ties its count to the chain.

Plain data only; every list bounded.
"""

from __future__ import annotations

from typing import Any

import audit_chain
import audit_signing
from models import AgentRun, AuditLog, Verification
from sqlalchemy import func
from sqlmodel import Session, select

from services.planning.project_docs import collect_access
from services.platform import audit_anchors

CHAIN, OBSERVED, SDLC, SEQ = (
    "audit_chain",
    "audit_chain_observed",
    "sdlc",
    "audit_seq",
)
LIMIT = 200
PACK_ACTIONS = "documentation_pack_"
# The Verifier's checks the secure SDLC report reads: ``name`` or ``name.scan``.
SDLC_CHECKS = (
    "tests_run",
    "claimed_tests_evidenced",
    "tests_removed",
    "secops.dependencies",
    "secops.secrets",
    "secops.sast",
    "security_probe",
    "wstg_tests",
    "protected_paths",
)


def _check_key(check: dict[str, Any]) -> str:
    name = str(check.get("name") or "")
    return f"{name}.{check['scan']}" if check.get("scan") else name


def _sdlc(session: Session, company_id: int, readings: list[dict]) -> list[dict]:
    task_of = {r.get("verification_id"): r.get("task_id") for r in readings}
    rows = session.exec(
        select(Verification, AgentRun.artifact_digest)
        .join(AgentRun, AgentRun.id == Verification.agent_run_id)
        .where(Verification.company_id == company_id)
        .order_by(Verification.id.desc())
        .limit(LIMIT)
    ).all()
    out = []
    for verification, artifact in sorted(rows, key=lambda r: r[0].id):
        outcomes: dict[str, str] = {}
        findings: dict[str, int] = {}
        for check in verification.checks or []:
            if not isinstance(check, dict):
                continue
            key = _check_key(check)
            if key not in SDLC_CHECKS:
                continue
            outcomes[key] = str(check.get("outcome") or "")[:20]
            if isinstance(check.get("findings"), list):
                findings[key] = len(check["findings"])
        if not outcomes:
            continue
        out.append(
            {
                "verification_id": verification.id,
                "run_id": verification.agent_run_id,
                "task_id": task_of.get(verification.id),
                "verdict": verification.verdict,
                "artifact_sha256": artifact,
                "observed_at": verification.observed_at.isoformat()
                if verification.observed_at
                else None,
                "checks": dict(sorted(outcomes.items())),
                "findings": dict(sorted(findings.items())),
            }
        )
    return out


def _actions(session: Session, company_id: int) -> list[tuple[str, int, int]]:
    rows = session.exec(
        select(AuditLog.action, func.min(AuditLog.chain_seq), func.count())
        .where(AuditLog.company_id == company_id, AuditLog.chain_seq.is_not(None))
        .group_by(AuditLog.action)
    ).all()
    return sorted(
        (str(a), int(first), int(n))
        for a, first, n in rows
        if a and not str(a).startswith(PACK_ACTIONS)
    )


def chain(session: Session, company_id: int) -> tuple[dict, dict]:
    """The ``audit_chain`` key and the ``audit_chain_observed`` one."""
    verified = audit_chain.verify_chain(session, company_id)
    coverage = audit_anchors.coverage(session, company_id)
    settings = audit_anchors.settings_for(session, company_id)
    actions = _actions(session, company_id)
    states = coverage.get("anchors") or []
    breaks = list(verified.get("breaks") or [])
    stable = {
        "broken": bool(breaks),
        "first_break": breaks[0] if breaks else None,
        "key_configured": audit_signing.is_signing_enabled(),
        "anchoring": bool(settings and settings.enabled),
        "anchor_failures": list(coverage.get("failures") or []),
        "verified_kinds": sorted(
            {a["kind"] for a in states if a.get("state") == "verified"}
        ),
    }
    newest = states[-1] if states else None
    observed = {
        "status": verified.get("status"),
        "mode": verified.get("mode"),
        "breaks": breaks,
        "rows": verified.get("rows") or 0,
        "head": verified.get("head"),
        "coverage": coverage.get("status"),
        "verified_through": coverage.get("verified_through") or 0,
        "covered_through": coverage.get("covered_through") or 0,
        "anchors": len(states),
        "newest_anchor": {
            k: newest.get(k) for k in ("kind", "seq", "state", "anchored_at")
        }
        if newest
        else None,
        "actions": {a: {"first": first, "rows": n} for a, first, n in actions},
    }
    return stable, observed


def _seq(session: Session, company_id: int, releases: list[dict]) -> list[dict]:
    ids: set[int] = set()
    for release in releases:
        parts = [*(release.get("publications") or []), *(release.get("undone") or [])]
        parts += [release.get("merge") or {}, release.get("review") or {}]
        ids |= {
            p["audit_log_id"] for p in parts if isinstance(p.get("audit_log_id"), int)
        }
    if not ids:
        return []
    rows = session.exec(
        select(AuditLog).where(AuditLog.company_id == company_id, AuditLog.id.in_(ids))
    ).all()
    return [collect_access.audit_row(a) for a in sorted(rows, key=lambda a: a.id)]


def entries(session: Session, company_id: int, snapshot: dict) -> dict[str, Any]:
    """The audit documents' keys, read after the rest of *snapshot*."""
    stable, observed = chain(session, company_id)
    return {
        collect_access.ACCESS: collect_access.access(session, company_id),
        collect_access.SOD: collect_access.segregation(session, company_id),
        CHAIN: stable,
        OBSERVED: observed,
        SDLC: _sdlc(session, company_id, snapshot.get("verifications") or []),
        SEQ: _seq(session, company_id, snapshot.get("transition") or []),
    }
