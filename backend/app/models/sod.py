"""Segregation of duties and the periodic access review (issue #543;
``docs/archive/design/SEGREGATION_OF_DUTIES.md``).

- ``SodPolicy``     — one per company, written only by a signed-in Owner: which
  approvals the rule holds (``off``, ``high_risk`` — the default — or ``all``),
  the single-person exception (granted with a reason, audited, honoured only
  while the company has one person able to approve), and the access review's
  interval and inactivity threshold. No row means the defaults.
- ``AccessReview``  — one completed access review: what was listed (members
  with their effective roles, API tokens, SSO and chat links, last activity),
  the Owner's decision on each item (confirmed or removed) and whether it was
  completed on time.
- ``EmergencyChange`` — a release or a held delivery a Manager let through
  as an emergency while the rule refused it (issue #831; COBIT 2019 BAI06.02):
  the subject, the reason (a person's words), who declared it and when, the
  deadline, and the after-the-fact approval by another person.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class SodPolicy(SQLModel, table=True):
    __tablename__ = "sod_policies"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", unique=True, index=True)
    # "off" | "high_risk" | "all" (``services/platform/sod.py``, ``MODES``).
    mode: str = "high_risk"
    # The single-person exception: an Owner's explicit, audited choice, never
    # a silent bypass. Honoured only while one person can approve.
    solo_exception: bool = False
    solo_reason: str | None = None
    solo_granted_by: str | None = None
    solo_granted_at: datetime | None = None
    review_interval_days: int = 90
    inactive_days: int = 90
    # Emergency changes (issue #831): at most this many in a rolling 30 days
    # (0 turns the path off), each approved by another person within the hours.
    emergency_cap: int = 3
    emergency_deadline_hours: int = 72
    updated_by: str | None = None
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


class AccessReview(SQLModel, table=True):
    __tablename__ = "access_reviews"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    # The due date this review answered (empty: the first one, due at once).
    due_at: datetime | None = None
    completed_at: datetime = Field(default_factory=_utcnow)
    completed_by: str
    completed_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    on_time: bool = True
    # [{kind, id, label, ..., decision}] as listed when it was completed.
    items: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    # {"members": n, "tokens": n, "confirmed": n, "removed": n, "inactive": n}
    summary: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    note: str | None = None
    audit_log_id: int | None = Field(default=None, foreign_key="audit_log.id")


class EmergencyChange(SQLModel, table=True):
    __tablename__ = "emergency_changes"

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="companies.id", index=True)
    # ``accept_held_delivery`` or ``release`` (``services/platform/sod.py``).
    action: str
    # The approval point's subject, as ``sod.enforce`` received it.
    subject_kind: str
    subject_id: int
    subject: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    # A person's words: shown escaped, never read as an instruction.
    reason: str
    # [{user_id, email, why}]: who asked for the work, read from the records.
    requesters: list[Any] = Field(default_factory=list, sa_column=Column(JSON))
    declared_by: str
    declared_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    declared_at: datetime = Field(default_factory=_utcnow, index=True)
    deadline: datetime
    approved_by: str | None = None
    approved_by_user_id: int | None = Field(default=None, foreign_key="users.id")
    approved_at: datetime | None = None
    approval_note: str | None = None
    audit_log_id: int | None = Field(default=None, foreign_key="audit_log.id")
    approval_audit_log_id: int | None = Field(default=None, foreign_key="audit_log.id")
