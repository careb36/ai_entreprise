"""A company's documentation template: its versions, the one in force, and who set it.

Issue #694; the template itself is ``doc_template.py``. Each version is an
audit row (``AUDIT_ACTION``) in the company's hash chain, holding the
normalised template, its version number and the sha256 the backend computed
over it, with the account that set it (``user_id``, and ``token_id`` when an
Owner's API token did). The version in force is the newest row; a row whose
template is ``null`` turns templates off. A version cannot be edited after
the fact, and every export names the version and digest it used.

This is the design's ``documentation_templates`` table kept in the chained
audit log instead, as ``services/loop/agent_config_history.py`` keeps agent
revisions: no migration, and the history is tamper-evident by construction.
A row whose stored digest does not match its template is not used: ``current``
falls back to no template rather than render with one the backend did not
check.

Only an Owner sets a template (the router checks the role; an Owner's API
token is named in the row by ``token_id``); no template is read from the
repository, a producer or an agent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from models.audit import AuditLog
from sqlmodel import Session, select

from services.planning.project_docs import doc_template
from services.platform.agent_service import AgentService

AUDIT_ACTION = "documentation_template_set"
HISTORY_LIMIT = 20


@dataclass(frozen=True)
class Version:
    """One version of a company's template, as its audit row holds it."""

    version: int
    template: dict[str, Any] | None
    sha256: str
    set_by: str
    set_at: str | None
    audit_id: int | None
    chain_seq: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "template": self.template,
            "sha256": self.sha256,
            "set_by": self.set_by,
            "set_at": self.set_at,
            "audit_id": self.audit_id,
            "chain_seq": self.chain_seq,
        }


def _interaction(company_id: int) -> str:
    return f"company:{company_id}:documentation_template"


def _version_of(row: AuditLog) -> Version | None:
    details = row.details if isinstance(row.details, dict) else {}
    template = details.get("template")
    number = details.get("version")
    stored = details.get("sha256")
    if not isinstance(number, int) or not isinstance(stored, str):
        return None
    try:
        checked = doc_template.normalize(template)
    except doc_template.InvalidTemplate:
        return None
    # The digest is recomputed, never read back as the truth.
    if checked != template or doc_template.digest(checked) != stored:
        return None
    return Version(
        version=number,
        template=checked,
        sha256=stored,
        set_by=str(row.agent_id or ""),
        set_at=row.created_at.isoformat() if row.created_at else None,
        audit_id=row.id,
        chain_seq=row.chain_seq,
    )


def _rows(session: Session, company_id: int, limit: int) -> list[AuditLog]:
    return list(
        session.exec(
            select(AuditLog)
            .where(
                AuditLog.company_id == company_id,
                AuditLog.action == AUDIT_ACTION,
            )
            .order_by(AuditLog.id.desc())
            .limit(limit)
        ).all()
    )


def current(session: Session, company_id: int | None) -> Version | None:
    """The version in force, or None (no template ever set, or turned off)."""
    if company_id is None:
        return None
    rows = _rows(session, company_id, 1)
    if not rows:
        return None
    found = _version_of(rows[0])
    if found is None or found.template is None:
        return None
    return found


def history(session: Session, company_id: int) -> list[Version]:
    """The newest versions first, at most ``HISTORY_LIMIT``; unreadable rows are left out."""
    out = []
    for row in _rows(session, company_id, HISTORY_LIMIT):
        found = _version_of(row)
        if found is not None:
            out.append(found)
    return out


def set_template(
    session: Session,
    company_id: int,
    raw: Any,
    *,
    by: str,
    user_id: int | None,
    token_id: int | None,
) -> Version:
    """Check *raw*, and record it as the next version (an Owner's call; the router checks).

    Raises ``doc_template.InvalidTemplate``. A template equal to the one in
    force records nothing and returns that version.
    """
    template = doc_template.normalize(raw)
    sha256 = doc_template.digest(template)
    latest = _rows(session, company_id, 1)
    before = _version_of(latest[0]) if latest else None
    if before is not None and before.sha256 == sha256:
        return before
    if not latest and template is None:
        # Turning off what was never set records nothing.
        return Version(0, None, sha256, "", None, None, None)
    if latest:
        details = latest[0].details if isinstance(latest[0].details, dict) else {}
        previous = details.get("version")
        number = previous + 1 if isinstance(previous, int) else len(latest) + 1
    else:
        number = 1
    row = AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=_interaction(company_id),
        agent_id=f"human:{by}",
        action=AUDIT_ACTION,
        details={
            "company_id": str(company_id),
            "version": number,
            "template": template,
            "sha256": sha256,
            "user_id": user_id,
            "token_id": token_id,
        },
        result={
            "from_sha256": before.sha256 if before else None,
            "to_sha256": sha256,
        },
        decision_signature=None,
        cost_tokens=0,
    )
    found = _version_of(row)
    if found is None:  # pragma: no cover - normalised and hashed above
        raise RuntimeError("the template row could not be read back")
    return found
