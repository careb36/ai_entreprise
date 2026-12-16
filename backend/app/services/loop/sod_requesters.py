"""Who asked for a piece of work, read from records (issue #543;
``docs/archive/design/SEGREGATION_OF_DUTIES.md``).

The segregation-of-duties rule (``services/platform/sod.py``) compares the
person approving with these; each is an observation the backend wrote, never
what the approver or an agent says:

- a sprint's tasks, runs and integration: the account that started the sprint
  (``sprints.started_by_user_id``, from the session at ``POST /v1/start_sprint``;
  empty for a sprint the platform opened, which is unattributed);
- a task: also whoever sent the intake request it came from or that repeats
  it (issue #871: ``intake_items.outcome_task_id`` of an accepted request,
  ``duplicate_of_task_id`` of a duplicate; the sender as the backend
  authenticated them, ``submitted_by``); a sprint's integration releases
  every task of the sprint, so all of their senders;
- a run: its task's, else the sprint its subject names;
- a specification or an architecture: the person whose email is in
  ``drafted_by`` (the last person who wrote or revised the draft; an agent's
  draft names no person). The sender of the request a specification came
  from is not a conflict there: approving a specification validates it
  against what the stakeholder asked for (ISO/IEC/IEEE 29148:2018,
  requirements validation), the sign-off this rule must not take from them.
"""

from __future__ import annotations

from collections.abc import Iterable

from models import (
    AgentRun,
    ApiToken,
    Architecture,
    BacklogItem,
    IntakeItem,
    Specification,
    Sprint,
)
from sqlalchemy import and_, or_
from sqlmodel import Session, select

from services.contracts import intake_rules as intake
from services.platform.sod import (
    Person,
    Requester,
    person_of_email,
    person_of_user_id,
)

STARTED = "started the sprint"
DRAFTED_SPEC = "drafted the specification"
DRAFTED_ARCH = "drafted the architecture"
SENT_INTAKE = "sent the intake request"
TOKEN_NAME_PREFIX = "api-token:"  # the email of a token's caller (``auth_deps``)


def person_of_record(session: Session, value: str | None) -> Person:
    """A person a record names by what the backend wrote from the session:
    an email, or an API token's caller (``api-token:<id>``), which stands for
    the token's creator as in ``sod.actor_of``. Anything else is nobody."""
    if not value or not value.startswith(TOKEN_NAME_PREFIX):
        return person_of_email(session, value)
    number = value[len(TOKEN_NAME_PREFIX) :]
    token = session.get(ApiToken, int(number)) if number.isdigit() else None
    if token is None:
        return Person()
    if token.created_by_user_id is not None:
        creator = person_of_user_id(session, token.created_by_user_id)
    else:
        creator = person_of_email(session, token.created_by)
    return Person(creator.user_id, creator.email, f"API token {token.name}", token.id)


def _unique(requesters: Iterable[Requester]) -> list[Requester]:
    seen: set[tuple] = set()
    out = []
    for r in requesters:
        key = (r.person.user_id, (r.person.email or "").casefold(), r.why)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def _starter(session: Session, sprint: Sprint | None) -> list[Requester]:
    if sprint is None or sprint.started_by_user_id is None:
        return []
    return [Requester(person_of_user_id(session, sprint.started_by_user_id), STARTED)]


def of_intake(
    session: Session, company_id: int, task_ids: list[int]
) -> list[Requester]:
    """The senders of the company's intake requests that became, or repeat,
    one of *task_ids*."""
    if not task_ids:
        return []
    rows = session.exec(
        select(IntakeItem).where(
            IntakeItem.company_id == company_id,
            or_(
                and_(
                    IntakeItem.status == intake.ACCEPTED,
                    IntakeItem.outcome_task_id.in_(task_ids),  # type: ignore[union-attr]
                ),
                and_(
                    IntakeItem.status == intake.DUPLICATE,
                    IntakeItem.duplicate_of_task_id.in_(task_ids),  # type: ignore[union-attr]
                ),
            ),
        )
    ).all()
    people = [person_of_record(session, row.submitted_by) for row in rows]
    return _unique(Requester(p, SENT_INTAKE) for p in people if p.known())


def of_sprint(session: Session, sprint: Sprint | None) -> list[Requester]:
    """Who asked for a sprint's work as a whole (its integration, a run that
    names only the sprint): its starter and the senders of its tasks."""
    if sprint is None:
        return []
    task_ids = list(
        session.exec(
            select(BacklogItem.id).where(BacklogItem.sprint_id == sprint.id)
        ).all()
    )
    return _unique(
        [*_starter(session, sprint), *of_intake(session, sprint.company_id, task_ids)]
    )


def of_task(session: Session, item: BacklogItem) -> list[Requester]:
    """Who asked for one task: its sprint's starter and its request's sender."""
    sprint = session.get(Sprint, item.sprint_id) if item.sprint_id else None
    if sprint is None:
        return []
    return _unique(
        [*_starter(session, sprint), *of_intake(session, sprint.company_id, [item.id])]
    )


def sprint_of_run(session: Session, run: AgentRun) -> Sprint | None:
    """The sprint a run's work belongs to, in the run's own company."""
    subject = run.subject or {}
    sprint_id = subject.get("sprint_id")
    item_id = subject.get("backlog_item_id")
    if isinstance(item_id, int):
        item = session.get(BacklogItem, item_id)
        if item is not None:
            sprint_id = item.sprint_id
    if not isinstance(sprint_id, int):
        return None
    sprint = session.get(Sprint, sprint_id)
    if sprint is None or sprint.company_id != run.company_id:
        return None
    return sprint


def of_run(session: Session, run: AgentRun) -> list[Requester]:
    sprint = sprint_of_run(session, run)
    if sprint is None:
        return []
    item_id = (run.subject or {}).get("backlog_item_id")
    item = session.get(BacklogItem, item_id) if isinstance(item_id, int) else None
    if item is not None and item.sprint_id == sprint.id:
        return of_task(session, item)
    return of_sprint(session, sprint)


def of_specification(session: Session, spec: Specification) -> list[Requester]:
    person = person_of_email(session, spec.drafted_by)
    return [Requester(person, DRAFTED_SPEC)] if person.known() else []


def of_architecture(session: Session, arch: Architecture) -> list[Requester]:
    person = person_of_email(session, arch.drafted_by)
    return [Requester(person, DRAFTED_ARCH)] if person.known() else []
