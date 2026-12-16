"""The Manager agent held to the author of its policy (threat S13, issue #871;
``docs/archive/design/SEGREGATION_OF_DUTIES.md``).

The agent approves alone only what the company's ``ManagerPolicy`` lets it
(``manager_policy.py``). The person who wrote or last changed that policy
(``manager_policies.updated_by``, written from the session by
``PUT /v1/companies/{id}/manager_policy``) chose what it approves, so an
approval the agent takes under it is held to the segregation-of-duties rule
as that person's own: ``sod.enforce`` runs with them as the actor and the
item's requesters (``services/loop/sod_requesters.py``) before the agent
acts. Without this a requester could write a policy and let the agent
approve their own change (PCI DSS 4.0 Requirement 6.5: who requests a change
does not approve it, directly or through a delegate).

A refusal is the rule's ``sod_refused`` audit row (subject ``via:
manager_agent``); the agent does not act and the suggestion settles
``not_allowed`` with the sentence ``refusal`` writes, so a person decides.
A policy with no recorded author (written before authentication, or by the
local demo) is unattributed and does not hold the agent, as an unattributed
person's approval does not. The single-person exception applies as it does
to the person. The emergency path is a person's alone: the agent never
declares one.
"""

from __future__ import annotations

from models import (
    AgentRun,
    Architecture,
    BacklogItem,
    Specification,
    Sprint,
    SprintIntegration,
)
from models.manager import ManagerDecision
from sqlmodel import Session

from services.loop import sod_requesters
from services.management import manager_policy
from services.platform import sod

# (category, decision) the agent takes alone that are approvals the rule
# knows; the rest (send back, adopt a procedure, publish, answer, resume,
# undo) approve nobody's change.
ACTIONS = {
    ("accept_delivery", "accept"): sod.ACCEPT_HELD,
    ("accept_high_risk", "accept"): sod.ACCEPT_HELD,
    ("approve_run", "approve"): sod.APPROVE_RUN,
    ("merge_local", "merge"): sod.RELEASE,
    ("approve_specification", "approve"): sod.APPROVE_SPEC,
    ("approve_architecture", "approve"): sod.APPROVE_ARCH,
}
VIA = "manager_agent"


def author(session: Session, company_id: int) -> sod.Person | None:
    """The person who wrote or last changed the company's Manager policy."""
    row = manager_policy.row_for(session, company_id)
    if row is None:
        return None
    person = sod_requesters.person_of_record(session, row.updated_by)
    return person if person.known() else None


def requesters(session: Session, row: ManagerDecision) -> list[sod.Requester]:
    """Who asked for the item *row* is about, from the records."""
    kind, ident = row.item_kind, row.item_id
    if kind == "task":
        item = session.get(BacklogItem, ident)
        return sod_requesters.of_task(session, item) if item else []
    if kind in ("run", "task_branch"):
        run = session.get(AgentRun, ident)
        if run is None or run.company_id != row.company_id:
            return []
        return sod_requesters.of_run(session, run)
    if kind == "integration":
        integration = session.get(SprintIntegration, ident)
        if integration is None or integration.company_id != row.company_id:
            return []
        return sod_requesters.of_sprint(
            session, session.get(Sprint, integration.sprint_id)
        )
    if kind == "specification":
        spec = session.get(Specification, ident)
        return sod_requesters.of_specification(session, spec) if spec else []
    if kind == "architecture":
        arch = session.get(Architecture, ident)
        return sod_requesters.of_architecture(session, arch) if arch else []
    return []


def refusal(author_label: str, conflicts: list[str]) -> str:
    """The sentence a held suggestion records."""
    why = ", ".join(sorted(set(conflicts))) or "asked for this work"
    return (
        f"segregation of duties: {author_label}, who wrote or last changed the "
        f"Manager policy, {why}; the agent does not approve it under that "
        "policy, so another person decides"
    )


def hold(session: Session, company_id: int, row: ManagerDecision) -> str | None:
    """Apply the rule to the approval *row* suggests, as its policy's author's;
    the refusal's sentence, or ``None`` when the agent may go on.

    Call it before the action: a refusal's audit row is committed."""
    action = ACTIONS.get((row.category, row.suggested_decision or ""))
    if action is None:
        return None
    actor = author(session, company_id)
    found = requesters(session, row)
    subject = {
        "kind": row.item_kind,
        "id": row.item_id,
        "via": VIA,
        "manager_decision_id": row.id,
    }
    try:
        sod.enforce(session, company_id, action, subject, actor, found)
    except sod.SodRefused:
        conflicts = [r.why for r in found if actor and sod.same_person(actor, r.person)]
        label = (actor.label or actor.email) if actor else "the policy's author"
        return refusal(label, conflicts)
    return None
