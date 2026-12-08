"""Emergency changes (issue #831; ``docs/archive/design/SEGREGATION_OF_DUTIES.md``, (5)).

COBIT 2019 BAI06.02 (Manage emergency changes) and ITIL 4 change enablement's
emergency change: a change too urgent to wait for the normal authorisation
goes through on its own path, is recorded, and is authorised after the fact
within a set time. Here the normal authorisation is segregation of duties'
second person (``sod.py``): a Manager who asked for a release or a held
delivery, and whom the rule therefore refuses, may let it through as an
emergency with a reason.

- **Declared** at the approval point, by ``sod.enforce`` when the caller
  passes the person's reason and the rule refuses: only for a release or a
  held delivery (``ACTIONS``), only by a signed-in person (an API token
  never declares one), within the company's cap (``emergency_cap`` in a
  rolling ``WINDOW_DAYS``; 0 turns the path off) and only while another
  person who can approve, neither the declarer nor a requester, exists to
  approve it afterwards. The row (subject, reason, requesters read from the
  records, who, when, the deadline ``emergency_deadline_hours`` later) and its
  audit row ``sod_emergency_declared`` are committed before the change is
  made, as the single-person exception's audit row is; a change that then
  fails is still reviewed after the fact (ITIL's review of every emergency
  change). The same declarer asking again for the same change while it is
  pending reuses it (``sod_emergency_applied``): a retry after a failed merge,
  or the merge after the integration's review, uses the cap once.
- **Approved** after the fact by another person (``approve``): the same
  ``sod.enforce`` holds it (``sod.APPROVE_EMERGENCY``), with the requesters
  and the declarer as the conflicts, in every mode and with no single-person
  exception. Audited ``sod_emergency_approved``; an approval after the
  deadline is recorded late.
- **State** (``state_of``, pure): ``pending`` until approved or past the
  deadline, ``approved``, ``overdue``. An overdue one, or one approved late, is
  a violation (``violates``); the report counts it, the access review and the
  brief list the open ones.

The reason is a person's words: whitespace is collapsed to one line, it is
bounded, and every reader shows it as text (the chat escapes it,
``services/integrations/chat_regressions.py``). The platform records the
subject by kind and id; who asked for it comes from the caller's records.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from models import EmergencyChange, SodPolicy, User
from sqlalchemy import func
from sqlmodel import Session, select

from services.platform import locks, sod
from services.platform.agent_service import AgentService
from services.platform.sod import Person, Requester

ACTIONS = frozenset({sod.ACCEPT_HELD, sod.RELEASE})
WINDOW_DAYS = 30
REASON_MIN = 10
NOTE_MAX = 500
LIST_LIMIT = 20
DECLARER = "declared the emergency"
STATES = ("pending", "approved", "overdue")
# The review of an integration and its merge are one change for reuse.
_SAME_CHANGE = {"sprint_integration_review": "sprint_integration"}


class EmergencyRefused(ValueError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def change_key(kind: str | None, subject_id: Any) -> tuple[str, int]:
    """Pure: the change a subject names (an integration's review is its merge's)."""
    kind = str(kind or "")
    return _SAME_CHANGE.get(kind, kind), int(subject_id or 0)


def state_of(deadline: datetime, approved_at: datetime | None, now: datetime) -> str:
    """Pure: ``approved``, else ``overdue`` once past the deadline, else ``pending``."""
    if approved_at is not None:
        return "approved"
    return "overdue" if now > deadline else "pending"


def violates(deadline: datetime, approved_at: datetime | None, now: datetime) -> bool:
    """Pure: not approved by its deadline (overdue now, or approved late)."""
    if approved_at is not None:
        return approved_at > deadline
    return now > deadline


def clean(text: str | None) -> str:
    """A person's words on one line: whitespace collapsed, ends trimmed."""
    return " ".join((text or "").split())


def used(session: Session, company_id: int, now: datetime | None = None) -> int:
    """How many emergency changes the company declared in the rolling window."""
    since = (now or _now()) - timedelta(days=WINDOW_DAYS)
    return int(
        session.exec(
            select(func.count(EmergencyChange.id)).where(
                EmergencyChange.company_id == company_id,
                EmergencyChange.declared_at >= since,
            )
        ).one()
        or 0
    )


def _audit(session, company_id, actor_label, action, details, result, commit):
    return AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"sod:{company_id}",
        agent_id=f"human:{actor_label}",
        action=action,
        details={"company_id": company_id, **details},
        result=result,
        decision_signature=None,
        cost_tokens=0,
        commit=commit,
    )


def _pending(session, company_id, action, key, user_id, now):
    rows = session.exec(
        select(EmergencyChange).where(
            EmergencyChange.company_id == company_id,
            EmergencyChange.action == action,
            EmergencyChange.declared_by_user_id == user_id,
            EmergencyChange.approved_at.is_(None),  # type: ignore[union-attr]
            EmergencyChange.deadline >= now,
        )
    ).all()
    for row in rows:
        if change_key(row.subject_kind, row.subject_id) == key:
            return row
    return None


def _why_not(policy, action, actor, text) -> str | None:
    if action not in ACTIONS:
        return "an emergency covers a release or a held delivery."
    if actor is None or actor.user_id is None or actor.token_id is not None:
        return "it is declared by a signed-in person, not an API token."
    if not REASON_MIN <= len(text) <= sod.REASON_MAX:
        return f"say why in {REASON_MIN} to {sod.REASON_MAX} characters."
    if policy.emergency_cap <= 0:
        return "the company's policy turns emergency changes off."
    return None


def declare(
    session: Session,
    policy: SodPolicy,
    action: str,
    subject: dict[str, Any],
    actor: Person | None,
    requesters: list[Requester],
    reason: str,
    now: datetime | None = None,
) -> tuple[EmergencyChange | None, str | None]:
    """The emergency change recorded (or the declarer's pending one reused),
    or ``(None, why not)``. Called by ``sod.enforce`` once the rule refused."""
    now = now or _now()
    company_id = policy.company_id
    text = clean(reason)
    why_not = _why_not(policy, action, actor, text)
    if why_not:
        return None, why_not
    key = change_key(subject.get("kind"), subject.get("id"))
    label = actor.email or actor.label
    pending = _pending(session, company_id, action, key, actor.user_id, now)
    if pending is not None:
        _audit(
            session,
            company_id,
            label,
            "sod_emergency_applied",
            {"emergency_change_id": pending.id, "action": action, "subject": subject},
            {"outcome": "emergency", "deadline": _iso(pending.deadline)},
            commit=True,
        )
        return pending, None
    locks.in_transaction(session, locks.SOD_EMERGENCY, company_id)
    if used(session, company_id, now) >= policy.emergency_cap:
        return None, (
            f"the company used its {policy.emergency_cap} emergency changes of "
            f"the last {WINDOW_DAYS} days."
        )
    conflicts = {actor.user_id} | {r.person.user_id for r in requesters}
    if not set(sod.approvers(session, company_id)) - conflicts:
        return None, "no other person who can approve could approve it afterwards."
    row = EmergencyChange(
        company_id=company_id,
        action=action,
        subject_kind=str(subject.get("kind") or ""),
        subject_id=key[1],
        subject=subject,
        reason=text,
        requesters=[
            {"user_id": r.person.user_id, "email": r.person.email, "why": r.why}
            for r in requesters
        ],
        declared_by=label,
        declared_by_user_id=actor.user_id,
        declared_at=now,
        deadline=now + timedelta(hours=policy.emergency_deadline_hours),
    )
    session.add(row)
    session.flush()
    audit = _audit(
        session,
        company_id,
        label,
        "sod_emergency_declared",
        {"emergency_change_id": row.id, "action": action, "subject": subject},
        {"reason": text, "deadline": _iso(row.deadline), "mode": policy.mode},
        commit=False,
    )
    row.audit_log_id = audit.id
    session.add(row)
    session.commit()
    return row, None


def approve(
    session: Session,
    company_id: int,
    change_id: int,
    actor: Person | None,
    note: str | None = None,
    now: datetime | None = None,
) -> EmergencyChange:
    """Another person's after-the-fact approval; raises ``EmergencyRefused`` or
    ``sod.SodRefused`` (the requester or the declarer approving)."""
    now = now or _now()
    if actor is None or actor.user_id is None or actor.token_id is not None:
        raise EmergencyRefused(
            403, "An emergency change is approved by a signed-in person, not a token."
        )
    locks.in_transaction(session, locks.SOD_EMERGENCY, company_id)
    row = session.get(EmergencyChange, change_id)
    if row is None or row.company_id != company_id:
        raise EmergencyRefused(404, "Emergency change not found")
    if row.approved_at is not None:
        raise EmergencyRefused(409, "This emergency change is approved already.")
    conflicts = [
        Requester(Person(r.get("user_id"), r.get("email")), str(r.get("why") or ""))
        for r in row.requesters or []
        if isinstance(r, dict)
    ]
    conflicts.append(
        Requester(Person(row.declared_by_user_id, row.declared_by), DECLARER)
    )
    subject = {
        "kind": "emergency_change",
        "id": row.id,
        "action": row.action,
        "covers": {"kind": row.subject_kind, "id": row.subject_id},
    }
    sod.enforce(session, company_id, sod.APPROVE_EMERGENCY, subject, actor, conflicts)
    row.approved_by = actor.email or actor.label
    row.approved_by_user_id = actor.user_id
    row.approved_at = now
    row.approval_note = clean(note)[:NOTE_MAX] or None
    session.add(row)
    session.flush()
    audit = _audit(
        session,
        company_id,
        row.approved_by,
        "sod_emergency_approved",
        {"emergency_change_id": row.id, "action": row.action, "subject": subject},
        {
            "on_time": not violates(row.deadline, now, now),
            "deadline": _iso(row.deadline),
            "note": row.approval_note,
        },
        commit=False,
    )
    row.approval_audit_log_id = audit.id
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


# ---------------------------------------------------------------------------
# Reading them: the report, the access review, the brief, the inbox
# ---------------------------------------------------------------------------


def _who(session: Session, user_id: int | None, fallback: str | None):
    """A person by id and name; never the email the row keeps for the audit."""
    user = session.get(User, user_id) if user_id is not None else None
    label = (user.full_name or user.email) if user else fallback
    return {"user_id": user_id, "label": label}


def serialize(
    session: Session, row: EmergencyChange, now: datetime | None = None
) -> dict[str, Any]:
    now = now or _now()
    approved = row.approved_at is not None
    return {
        "id": row.id,
        "action": row.action,
        "subject": {"kind": row.subject_kind, "id": row.subject_id},
        "reason": row.reason,
        "requesters": [
            {**_who(session, r.get("user_id"), None), "why": r.get("why")}
            for r in row.requesters or []
            if isinstance(r, dict)
        ],
        "declared_by": _who(session, row.declared_by_user_id, row.declared_by),
        "declared_at": _iso(row.declared_at),
        "deadline": _iso(row.deadline),
        "state": state_of(row.deadline, row.approved_at, now),
        "violation": violates(row.deadline, row.approved_at, now),
        "on_time": (row.approved_at <= row.deadline) if approved else None,
        "approved_by": (
            _who(session, row.approved_by_user_id, row.approved_by)
            if approved
            else None
        ),
        "approved_at": _iso(row.approved_at),
        "approval_note": row.approval_note,
    }


def rows_of(session: Session, company_id: int, open_only: bool = False):
    query = select(EmergencyChange).where(EmergencyChange.company_id == company_id)
    if open_only:
        query = query.where(EmergencyChange.approved_at.is_(None))  # type: ignore[union-attr]
    return list(
        session.exec(
            query.order_by(
                EmergencyChange.declared_at.desc(), EmergencyChange.id.desc()
            )
        ).all()
    )


def listing(
    session: Session,
    company_id: int,
    now: datetime | None = None,
    open_only: bool = False,
) -> list[dict[str, Any]]:
    """Every emergency change (or only those not yet approved), newest first."""
    now = now or _now()
    return [serialize(session, r, now) for r in rows_of(session, company_id, open_only)]


def counts(
    session: Session, company_id: int, now: datetime | None = None
) -> dict[str, Any]:
    """Each state counted, the late approvals, and the cap's use in the window."""
    now = now or _now()
    rows = rows_of(session, company_id)
    states = [state_of(r.deadline, r.approved_at, now) for r in rows]
    policy = sod.policy_of(session, company_id)
    return {
        **{s: states.count(s) for s in STATES},
        "late": sum(
            1 for r in rows if r.approved_at is not None and r.approved_at > r.deadline
        ),
        "violations": sum(1 for r in rows if violates(r.deadline, r.approved_at, now)),
        "used": used(session, company_id, now),
        "cap": policy.emergency_cap,
        "window_days": WINDOW_DAYS,
        "deadline_hours": policy.emergency_deadline_hours,
    }


def covered(
    index: dict[tuple[str, tuple[str, int], int], EmergencyChange],
    action: str,
    kind: str,
    subject_id: int,
    user_id: int | None,
    now: datetime,
) -> bool | None:
    """Pure over *index* (``index_of``): ``None`` when no emergency change
    covers the approval, else whether it was approved by its deadline or is
    still within it."""
    if user_id is None:
        return None
    row = index.get((action, change_key(kind, subject_id), user_id))
    if row is None:
        return None
    return not violates(row.deadline, row.approved_at, now)


def index_of(session: Session, company_id: int) -> dict[tuple, EmergencyChange]:
    """The latest emergency change per (action, change, declarer)."""
    out: dict[tuple, EmergencyChange] = {}
    for row in reversed(rows_of(session, company_id)):  # oldest first, latest wins
        if row.declared_by_user_id is None:
            continue
        key = change_key(row.subject_kind, row.subject_id)
        out[(row.action, key, row.declared_by_user_id)] = row
    return out
