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

- **Serialized writes.** ``set_template`` takes a per-company transaction
  lock (``locks.in_transaction``, ``pg_advisory_xact_lock`` on Postgres)
  before it reads the newest version, so two Owners saving at once get
  versions N+1 and N+2, never two N+1. Versions are read in the chain's
  order (``chain_seq``), the order the chain lock gives the appends.
- **A version pins everything an export reads.** The row records the
  ``{project}`` value (the company's name when the version was set) beside
  the template, so an export is a function of the pack and the version
  alone: a later rename or a new version cannot change the bytes of an
  export named by its version (``by_version``). A rename reaches exports
  once an Owner saves the template again, which records a new version.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from models.audit import AuditLog
from sqlmodel import Session, select

from services.contracts import edit_tags, refusals
from services.planning.project_docs import doc_template, logo_store
from services.platform import locks
from services.platform.agent_service import AgentService

AUDIT_ACTION = "documentation_template_set"
HISTORY_LIMIT = 20
LOCK = "documentation_template"


class EditedMeanwhile(ValueError):
    """The template in force is not the one the writer started from."""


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
    project: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "template": self.template,
            "sha256": self.sha256,
            "set_by": self.set_by,
            "set_at": self.set_at,
            "audit_id": self.audit_id,
            "chain_seq": self.chain_seq,
            "project": self.project,
        }


def _interaction(company_id: int) -> str:
    return f"company:{company_id}:documentation_template"


def _version_of(row: AuditLog) -> Version | None:
    details = row.details if isinstance(row.details, dict) else {}
    template = details.get("template")
    number = details.get("version")
    stored = details.get("sha256")
    project = details.get("project", "")
    if not isinstance(number, int) or not isinstance(stored, str):
        return None
    if not isinstance(project, str):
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
        project=project,
    )


def _rows(session: Session, company_id: int, limit: int) -> list[AuditLog]:
    return list(
        session.exec(
            select(AuditLog)
            .where(
                AuditLog.company_id == company_id,
                AuditLog.action == AUDIT_ACTION,
            )
            # The chain's order: the order the chain lock appended them in.
            .order_by(AuditLog.chain_seq.desc(), AuditLog.id.desc())  # type: ignore[union-attr]
            .limit(limit)
        ).all()
    )


def by_version(session: Session, company_id: int, version: int) -> Version | None:
    """The stored *version* of the company's template, or None (absent or unreadable)."""
    for row in _rows(session, company_id, 10_000):
        found = _version_of(row)
        if found is not None and found.version == version:
            return found
    return None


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


def edit_tag(session: Session, company_id: int) -> str:
    """The tag of the template in force, which a save names (``contracts/edit_tags``)."""
    found = current(session, company_id)
    return found.sha256 if found is not None else edit_tags.NOTHING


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
    project: str = "",
    made_from: str | None = None,
) -> Version:
    """Check *raw*, and record it as the next version (an Owner's call; the router checks).

    *project* is the ``{project}`` value the version pins (the company's name
    now). A ``logo`` must name a logo uploaded for this company whose stored
    bytes still hash to it (``logo_store``). Raises
    ``doc_template.InvalidTemplate``. A template and project
    equal to the version in force record nothing and return that version.
    *made_from* is the ``edit_tag`` the writer started from: when another
    version is in force now, ``EditedMeanwhile`` and nothing is recorded.
    """
    template = doc_template.normalize(raw)
    logo = (template or {}).get("logo")
    if logo and logo_store.verified_png(session, company_id, logo) is None:
        raise doc_template.InvalidTemplate(refusals.say("template_logo_unknown"))
    sha256 = doc_template.digest(template)
    project = project if template is not None else ""
    # Held until the transaction ends (audit_interaction commits): the read,
    # the version number and the append are one step per company.
    locks.in_transaction(session, LOCK, company_id)
    rows = _rows(session, company_id, 10_000)
    before = _version_of(rows[0]) if rows else None
    if before is not None and before.sha256 == sha256 and before.project == project:
        return before
    if not rows and template is None:
        # Turning off what was never set records nothing.
        return Version(0, None, sha256, "", None, None, None)
    if edit_tags.is_stale(made_from, edit_tag(session, company_id)):
        by = (before.set_by if before else "").removeprefix("human:") or "?"
        raise EditedMeanwhile(refusals.say("edited_meanwhile", by=by))
    numbers = [
        r.details.get("version")
        for r in rows
        if isinstance(r.details, dict) and isinstance(r.details.get("version"), int)
    ]
    number = max(numbers, default=0) + 1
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
            "project": project,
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
