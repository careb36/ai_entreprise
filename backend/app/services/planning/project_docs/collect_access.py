"""Reading what the access review and the segregation-of-duties matrix read (``collect``, issue #697).

Two snapshot keys, each an observation the backend made itself. Who did
something is reduced to a code: the account's effective company role now
(``Owner``, ``Manager``, ``Viewer``: its own role raised by its teams),
``former`` (an account that is no longer a member), ``agent`` (a name with no
account, such as the Manager agent) or ``no_account``. Names, addresses, a
token's name and an exception's reason are free text and are never read.

- ``access``: the members counted by effective role; each API token with the
  role it acts with, its scopes, when it was created, expires and was revoked,
  and its creator's code (its last use moves with every call and is left out:
  the access review records who was inactive when it was completed); each
  completed access review (``AccessReview``) with its due date, completion,
  whether it was on time, its counts, who completed it and its audit row; the
  review's interval and inactivity threshold (``SodPolicy``, defaults without a
  row); and the audit rows that granted or removed access (``ACCESS_ACTIONS``),
  each with its sequence number, action, time and chain hash, never details.
- ``sod``: the policy (mode, the actions it holds, the single-person
  exception); every approval recorded, with the approver's code, its status
  (``separated``, ``exception``, ``violation``, ``unattributed`` or
  ``not_a_person``) and its conflicts as codes; the ``sod_refused`` audit
  rows; and how many times each identity did each duty, people by effective
  role and agents by role, in two groups (a role name can be both).

The approvals are those ``services/management/sod_report.py`` reports, read
again here since planning may import neither management nor loop; the rule
itself is the platform's (``services/platform/sod``). Every entry carries the
sha256 the backend computed over it. Plain data only, bounded.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from models import (
    AccessReview,
    AgentRun,
    ApiToken,
    Architecture,
    AuditLog,
    BacklogItem,
    IntegrationReview,
    RunPublication,
    RunReview,
    Specification,
    Sprint,
    SprintIntegration,
    TaskEvent,
    Verification,
)
from models.agent_run import TASK_WORKER_PRODUCER
from sqlalchemy import func
from sqlmodel import Session, select

from services.planning.project_docs.refs import digest
from services.platform import sod, teams

ACCESS, SOD = "access", "sod"
LIMIT = 200
ACCESS_ACTIONS = (
    "invitation_created",
    "invitation_accepted",
    "invitation_revoked",
    "member_role_changed",
    "member_removed",
    "team_member_added",
    "team_member_removed",
    "api_token_created",
    "sso_identity_link",
    "sso_identity_unlink",
    "access_review_completed",
)
REFUSED, EXCEPTED = "sod_refused", "sod_exception_applied"
DUTIES = ("request", "plan", "deliver", "verify", "approve", "release")
STARTED, DRAFTED_SPEC, DRAFTED_ARCH = (
    "started_sprint",
    "drafted_specification",
    "drafted_architecture",
)
FORMER, AGENT, NO_ACCOUNT = "former", "agent", "no_account"
# Task event actors that are the platform, not an agent role.
NOT_AGENTS = {"system", "gate", "person"}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _hashed(entry: dict[str, Any]) -> dict[str, Any]:
    return {**entry, "sha256": digest(entry)}


def _code(person: sod.Person, roles: dict[int, str]) -> str:
    """Who a person is in the pack: a role now, ``former``, ``agent`` or ``no_account``."""
    if person.user_id is not None:
        return roles.get(person.user_id, FORMER)
    if person.email:
        return FORMER  # an address with no account left
    return AGENT if person.label else NO_ACCOUNT


def audit_row(audit: AuditLog) -> dict[str, Any]:
    return {
        "audit_log_id": audit.id,
        "seq": audit.chain_seq,
        "action": audit.action,
        "at": _iso(audit.created_at),
        "chain_hash": audit.chain_hash,
    }


def _rows(session: Session, company_id: int, actions: tuple[str, ...]) -> list:
    rows = session.exec(
        select(AuditLog)
        .where(AuditLog.company_id == company_id, AuditLog.action.in_(actions))
        .order_by(AuditLog.id.desc())
        .limit(LIMIT)
    ).all()
    return sorted(rows, key=lambda a: a.id)


# --- access --------------------------------------------------------------------


def _tokens(session: Session, company_id: int, roles: dict[int, str]) -> list:
    rows = session.exec(
        select(ApiToken)
        .where(ApiToken.company_id == company_id)
        .order_by(ApiToken.id.desc())
        .limit(LIMIT)
    ).all()
    return [
        _hashed(
            {
                "id": t.id,
                "role": t.role,
                "scopes": sorted(str(s)[:40] for s in t.scopes or [])[:20],
                "created_at": _iso(t.created_at),
                "expires_at": _iso(t.expires_at),
                "revoked_at": _iso(t.revoked_at),
                "by": _code(sod.person_of_user_id(session, t.created_by_user_id), roles)
                if t.created_by_user_id is not None
                else NO_ACCOUNT,
            }
        )
        for t in sorted(rows, key=lambda t: t.id)
    ]


def _reviews(session: Session, company_id: int, roles: dict[int, str]) -> list:
    rows = session.exec(
        select(AccessReview)
        .where(AccessReview.company_id == company_id)
        .order_by(AccessReview.id.desc())
        .limit(LIMIT)
    ).all()
    audits = {
        a.id: a
        for a in session.exec(
            select(AuditLog).where(
                AuditLog.company_id == company_id,
                AuditLog.id.in_([r.audit_log_id for r in rows if r.audit_log_id]),
            )
        ).all()
    }
    out = []
    for review in sorted(rows, key=lambda r: r.id):
        summary = review.summary if isinstance(review.summary, dict) else {}
        audit = audits.get(review.audit_log_id)
        who = sod.person_of_user_id(session, review.completed_by_user_id)
        out.append(
            _hashed(
                {
                    "id": review.id,
                    "due_at": _iso(review.due_at),
                    "completed_at": _iso(review.completed_at),
                    "on_time": bool(review.on_time),
                    "by": _code(who, roles) if who.known() else NO_ACCOUNT,
                    "summary": {
                        k: int(summary[k])
                        for k in (
                            "members",
                            "tokens",
                            "confirmed",
                            "removed",
                            "inactive",
                        )
                        if isinstance(summary.get(k), int)
                    },
                    "audit_log_id": review.audit_log_id,
                    "seq": audit.chain_seq if audit else None,
                    "chain_hash": audit.chain_hash if audit else None,
                }
            )
        )
    return out


def access(session: Session, company_id: int) -> dict[str, Any]:
    """The ``access`` snapshot key."""
    roles = teams.members_with_role(session, company_id, "Viewer")
    policy = sod.policy_of(session, company_id)
    return {
        "members": dict(sorted(Counter(roles.values()).items())),
        "tokens": _tokens(session, company_id, roles),
        "reviews": _reviews(session, company_id, roles),
        "interval_days": policy.review_interval_days,
        "inactive_days": policy.inactive_days,
        "changes": [audit_row(a) for a in _rows(session, company_id, ACCESS_ACTIONS)],
    }


# --- segregation of duties ------------------------------------------------------


def status_of(
    approver: sod.Person, requesters: list[tuple[sod.Person, str]], excepted: bool
) -> tuple[str, list[str]]:
    """Pure: an approval's status and its conflicts (``sod_report.status_of``)."""
    if not approver.known():
        return "not_a_person", []
    known = [(p, why) for p, why in requesters if p.known()]
    if not known:
        return "unattributed", []
    conflicts = sorted({why for p, why in known if sod.same_person(approver, p)})
    if not conflicts:
        return "separated", []
    return ("exception" if excepted else "violation"), conflicts


def _starter(session: Session, sprint_id: Any) -> list[tuple[sod.Person, str]]:
    sprint = session.get(Sprint, sprint_id) if isinstance(sprint_id, int) else None
    if sprint is None or sprint.started_by_user_id is None:
        return []
    return [(sod.person_of_user_id(session, sprint.started_by_user_id), STARTED)]


def _run_sprint(session: Session, run: AgentRun) -> tuple[int | None, int | None]:
    """The task (an in-house delivery) and the sprint a run belongs to."""
    subject = run.subject or {}
    item_id, sprint_id = subject.get("backlog_item_id"), subject.get("sprint_id")
    item = session.get(BacklogItem, item_id) if isinstance(item_id, int) else None
    if item is not None:
        sprint_id = item.sprint_id
    sprint = session.get(Sprint, sprint_id) if isinstance(sprint_id, int) else None
    if sprint is None or sprint.company_id != run.company_id:
        return None, None
    task = item.id if item and run.producer == TASK_WORKER_PRODUCER else None
    return task, sprint.id


def _person(user_id: Any, session: Session) -> sod.Person:
    uid = user_id if isinstance(user_id, int) and user_id > 0 else None
    return sod.person_of_user_id(session, uid)


def _raw_approvals(session: Session, company_id: int) -> list[tuple]:
    """``(action, kind, id, approver, requesters, at)`` for every approval recorded."""
    out: list[tuple] = []
    for model, action, kind, why in (
        (Specification, sod.APPROVE_SPEC, "specification", DRAFTED_SPEC),
        (Architecture, sod.APPROVE_ARCH, "architecture", DRAFTED_ARCH),
    ):
        for doc in session.exec(
            select(model).where(
                model.company_id == company_id, model.approved_by.is_not(None)
            )
        ).all():
            approver = sod.person_of_email(session, doc.approved_by)
            if not approver.known():
                approver = sod.Person(label=doc.approved_by or "")
            drafter = sod.person_of_email(session, doc.drafted_by)
            requesters = [(drafter, why)] if drafter.known() else []
            out.append((action, kind, doc.id, approver, requesters, doc.approved_at))
    for review in session.exec(
        select(IntegrationReview).where(
            IntegrationReview.company_id == company_id,
            IntegrationReview.event == "approve",
            IntegrationReview.outcome == "approved",
        )
    ).all():
        approver = _person(review.author_user_id, session)
        out.append(
            (
                sod.RELEASE,
                "sprint_integration_review",
                review.integration_id,
                approver if approver.known() else sod.Person(label="agent"),
                _starter(session, review.sprint_id),
                review.created_at,
            )
        )
    for row in session.exec(
        select(SprintIntegration).where(SprintIntegration.company_id == company_id)
    ).all():
        merged = (row.details or {}).get("local_merge")
        if not isinstance(merged, dict):
            continue
        approver = _person(merged.get("merged_by_user_id"), session)
        out.append(
            (
                sod.RELEASE,
                "sprint_integration",
                row.id,
                approver,
                _starter(session, row.sprint_id),
                row.created_at,
            )
        )
    for review in session.exec(
        select(RunReview).where(
            RunReview.company_id == company_id,
            RunReview.event == "approve",
            RunReview.outcome.in_(("accepted", "approval_recorded")),
        )
    ).all():
        run = session.get(AgentRun, review.agent_run_id)
        if run is None:
            continue
        task, sprint_id = _run_sprint(session, run)
        held = review.outcome == "accepted" and task is not None
        out.append(
            (
                sod.ACCEPT_HELD if held else sod.APPROVE_RUN,
                "task" if held else "agent_run",
                task if held else run.id,
                _person(review.author_user_id, session),
                _starter(session, sprint_id),
                review.created_at,
            )
        )
    for pub in session.exec(
        select(RunPublication).where(
            RunPublication.company_id == company_id, RunPublication.how == "local"
        )
    ).all():
        run = session.get(AgentRun, pub.agent_run_id)
        if run is None:
            continue
        out.append(
            (
                sod.RELEASE,
                "agent_run",
                run.id,
                _person(pub.published_by_user_id, session),
                _starter(session, _run_sprint(session, run)[1]),
                pub.created_at,
            )
        )
    return out


def _excepted(session: Session, company_id: int) -> set[tuple]:
    out = set()
    for row in _rows(session, company_id, (EXCEPTED,)):
        details = row.details if isinstance(row.details, dict) else {}
        subject = details.get("subject") or {}
        subject = subject if isinstance(subject, dict) else {}
        out.add(
            (
                details.get("action"),
                subject.get("kind"),
                subject.get("id"),
                details.get("actor_user_id"),
            )
        )
    return out


def _refusals(session: Session, company_id: int) -> list[dict[str, Any]]:
    out = []
    for row in _rows(session, company_id, (REFUSED,)):
        details = row.details if isinstance(row.details, dict) else {}
        subject = details.get("subject") or {}
        subject = subject if isinstance(subject, dict) else {}
        whys = [
            str(r.get("why") or "")[:60]
            for r in details.get("requesters") or []
            if isinstance(r, dict)
        ]
        out.append(
            _hashed(
                {
                    **audit_row(row),
                    "approval": str(details.get("action") or "")[:40],
                    "subject_kind": str(subject.get("kind") or "")[:40],
                    "subject_id": subject.get("id")
                    if isinstance(subject.get("id"), int)
                    else None,
                    "requesters": len(whys),
                }
            )
        )
    return out


def _duties(session, company_id, raw, roles) -> dict[str, dict[str, int]]:
    """Per identity, how many times each did each duty (``sod_report._matrix``):
    ``people`` by their effective role now (or ``former``, ``no_account``),
    ``agents`` by role or name (the Verifier is the platform)."""
    people: dict[str, Counter] = defaultdict(Counter)
    agents: dict[str, Counter] = defaultdict(Counter)

    def person(uid: Any) -> str:
        return roles.get(uid, FORMER) if isinstance(uid, int) else NO_ACCOUNT

    for uid, n in session.exec(
        select(Sprint.started_by_user_id, func.count())
        .where(Sprint.company_id == company_id, Sprint.started_by_user_id.is_not(None))
        .group_by(Sprint.started_by_user_id)
    ).all():
        people[person(uid)]["request"] += n
    for model in (Specification, Architecture):
        for drafted in session.exec(
            select(model.drafted_by).where(model.company_id == company_id)
        ).all():
            who = sod.person_of_email(session, drafted)
            if who.known():
                people[_code(who, roles)]["plan"] += 1
            elif drafted:
                agents[str(drafted)[:40]]["plan"] += 1
    for role, n in session.exec(
        select(AgentRun.agent_role, func.count())
        .where(AgentRun.company_id == company_id, AgentRun.agent_role.is_not(None))
        .group_by(AgentRun.agent_role)
    ).all():
        agents[str(role)[:40]]["deliver"] += n
    verified = session.exec(
        select(func.count())
        .select_from(Verification)
        .where(Verification.company_id == company_id)
    ).one()
    if verified:
        agents["Verifier"]["verify"] += verified
    for actor, n in session.exec(
        select(TaskEvent.actor, func.count())
        .where(TaskEvent.company_id == company_id, TaskEvent.event_type == "reviewed")
        .group_by(TaskEvent.actor)
    ).all():
        if actor and actor not in NOT_AGENTS:
            agents[str(actor)[:40]]["verify"] += n
    for uid, n in session.exec(
        select(RunReview.author_user_id, func.count())
        .where(
            RunReview.company_id == company_id,
            RunReview.event.in_(("comment", "request_changes")),
            RunReview.author_user_id > 0,
        )
        .group_by(RunReview.author_user_id)
    ).all():
        people[person(uid)]["verify"] += n
    for action, _kind, _id, approver, _req, _at in raw:
        duty = "release" if action == sod.RELEASE else "approve"
        if approver.known():
            people[_code(approver, roles)][duty] += 1
        else:
            agents[str(approver.label or AGENT)[:40]][duty] += 1
    for uid, n in session.exec(
        select(RunPublication.published_by_user_id, func.count())
        .where(
            RunPublication.company_id == company_id,
            RunPublication.how != "local",
            RunPublication.published_by_user_id.is_not(None),
        )
        .group_by(RunPublication.published_by_user_id)
    ).all():
        people[person(uid)]["release"] += n

    def table(counts: dict[str, Counter]) -> dict[str, dict[str, int]]:
        return {k: {d: counts[k][d] for d in DUTIES} for k in sorted(counts)}

    return {"people": table(people), "agents": table(agents)}


def segregation(session: Session, company_id: int) -> dict[str, Any]:
    """The ``sod`` snapshot key."""
    roles = teams.members_with_role(session, company_id, "Viewer")
    policy = sod.policy_of(session, company_id)
    excepted = _excepted(session, company_id)
    raw = _raw_approvals(session, company_id)
    approvals = []
    for action, kind, ident, approver, requesters, at in raw:
        status, conflicts = status_of(
            approver, requesters, (action, kind, ident, approver.user_id) in excepted
        )
        approvals.append(
            _hashed(
                {
                    "action": action,
                    "subject_kind": kind,
                    "subject_id": ident,
                    "by": _code(approver, roles),
                    "status": status,
                    "conflicts": conflicts,
                    "at": _iso(at),
                }
            )
        )
    approvals.sort(key=lambda a: (a["at"] or "", a["action"], a["subject_id"] or 0))
    held = sorted(sod.ALL_ACTIONS if policy.mode == "all" else sod.HIGH_RISK_ACTIONS)
    return {
        "policy": _hashed(
            {
                "saved": policy.id is not None,
                "mode": policy.mode,
                "held": [] if policy.mode == "off" else held,
                "solo_exception": bool(policy.solo_exception),
                "solo_in_force": bool(policy.solo_exception)
                and sod.solo_eligible(session, company_id),
                "solo_granted_at": _iso(policy.solo_granted_at),
                "approvers": len(sod.approvers(session, company_id)),
            }
        ),
        "approvals": approvals[-LIMIT:],
        "refusals": _refusals(session, company_id),
        "duties": _duties(session, company_id, raw, roles),
    }
