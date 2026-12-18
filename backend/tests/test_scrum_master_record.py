"""The ScrumMaster's track record and the escalation a decision names.

The triage prompt carries how second attempts went (and nothing without
them); a decision is judged by the escalation it names, which the worker
writes into it.

``services/learning/scrum_master.py``: the ScrumMaster answers an escalation
in a fixed format; the decision is recorded as a message to the assignee
(another attempt, with a brief) or to nobody in particular (a person decides),
and read back from the conversation. The shared rows are in
``scrum_master_helpers``.
"""

import json

import auth_tokens
import pytest
import scrum_master_helpers
import worker_stages
from config import settings
from models import (
    AgentMessage,
    AuditLog,
    PersonalNotification,
    Sprint,
    WorkflowDefinition,
)
from scrum_master_helpers import RETRY_ANSWER, TRIAGE, _blocked
from services.contracts import workflows
from services.learning import scrum_master
from services.loop import carry_over
from services.loop import workflow_definitions as defs
from services.loop import workflow_proposals as proposals
from services.loop.worker import procedures_round
from services.tasks.board import CARRIED_FROM_PREFIX
from sod_helpers import _person
from sqlmodel import select
from worker_stages import use_engine

# The shared fixtures.
company = scrum_master_helpers.company


def test_the_triage_prompt_carries_how_second_attempts_went(sqlite_session, company):
    company_row, sprint = company
    closed = Sprint(
        company_id=company_row.id, sprint_name="Sprint 1", status="completed"
    )
    sqlite_session.add(closed)
    sqlite_session.commit()
    sqlite_session.refresh(closed)
    note = f'{CARRIED_FROM_PREFIX} task 1 ("Sprint 0"), which was blocked: too short'
    briefed = f"{note}\n{scrum_master.BRIEF_PREFIX}Write it in full."
    for status, text in (("done", briefed), ("blocked", briefed), ("blocked", note)):
        _blocked(
            sqlite_session,
            closed,
            comments=[{"author": "System", "text": text}],
            status=status,
        )
    # Still open, so its outcome is unknown and it does not count.
    _blocked(sqlite_session, sprint, comments=[{"author": "System", "text": briefed}])
    item = _blocked(sqlite_session, sprint)

    assert scrum_master.track_record(sqlite_session, company_row.id) == {
        "total": 3,
        "done": 1,
        "briefed": 2,
        "briefed_done": 1,
    }
    prompt, _model, _system = scrum_master.prepare_triage(
        sqlite_session, company_row.id, item, TRIAGE
    )
    assert "## How second attempts went in this company" in prompt
    assert "1 of 3 tasks carried into another sprint got done." in prompt
    assert "With a brief from you: 1 of 2; without one: 0 of 1." in prompt
    assert prompt.index("How second attempts went") < prompt.index("DECISION:")


def test_without_second_attempts_the_prompt_has_no_track_record(
    sqlite_session, company
):
    company_row, sprint = company
    item = _blocked(sqlite_session, sprint)

    prompt, _model, _system = scrum_master.prepare_triage(
        sqlite_session, company_row.id, item, TRIAGE
    )

    assert "How second attempts went" not in prompt


def test_a_decision_is_judged_by_the_escalation_it_names(
    sqlite_session, company, monkeypatch
):
    """The worker records which escalation a decision answers. One that names an
    older escalation is dropped however late it was recorded; one that names the
    latest counts, until a person sends the task back after that escalation."""
    from datetime import UTC, datetime, timedelta

    company_row, sprint = company
    item = _blocked(sqlite_session, sprint, title="Answered late")
    now = datetime.now(UTC)

    def escalate(at):
        message = AgentMessage(
            company_id=company_row.id,
            sprint_id=sprint.id,
            backlog_item_id=item.id,
            from_name="Verifier",
            from_role="Verifier",
            to_role="ScrumMaster",
            kind="escalation",
            body=TRIAGE,
            created_at=at,
        )
        sqlite_session.add(message)
        sqlite_session.commit()
        sqlite_session.refresh(message)
        return message

    first = escalate(now - timedelta(seconds=60))
    second = escalate(now - timedelta(seconds=20))
    # The answer to the first escalation lands after the second was posted.
    person = {"decision": "person", "why": "needs a budget", "brief": ""}
    scrum_master.record_decision(
        sqlite_session,
        company_row.id,
        sprint.id,
        item.id,
        "QA",
        person,
        answers=first.id,
    )
    sqlite_session.commit()
    assert scrum_master.decision_for(sqlite_session, item.id) is None
    assert not carry_over.left_for_a_person(sqlite_session, item)

    retry = {"decision": "retry", "why": "cut short", "brief": "Write it in full."}
    recorded = scrum_master.record_decision(
        sqlite_session,
        company_row.id,
        sprint.id,
        item.id,
        "QA",
        retry,
        answers=second.id,
    )
    sqlite_session.commit()
    assert scrum_master.answered_escalation(recorded.body) == second.id
    assert scrum_master.parse_decision_body(recorded.body) == retry
    assert scrum_master.decision_for(sqlite_session, item.id) == retry

    # A send-back after the escalation it answers makes it stale, even though the
    # decision itself was recorded later still.
    item.comments = [
        *item.comments,
        {
            "author": "user",
            "text": "Sent back to work by a person.",
            "created_at": str((now - timedelta(seconds=10)).replace(tzinfo=None)),
        },
    ]
    sqlite_session.add(item)
    sqlite_session.commit()
    assert scrum_master.decision_for(sqlite_session, item.id) is None


def test_the_worker_names_the_escalation_in_the_decision(
    sqlite_session, company, monkeypatch
):
    from services.loop.worker import messages as worker_messages

    company_row, sprint = company
    item = _blocked(sqlite_session, sprint, title="Named by the worker")
    escalation = AgentMessage(
        company_id=company_row.id,
        sprint_id=sprint.id,
        backlog_item_id=item.id,
        from_name="Quality gate",
        from_role="Quality gate",
        to_role="ScrumMaster",
        kind="escalation",
        body=TRIAGE,
    )
    sqlite_session.add(escalation)
    sqlite_session.commit()
    sqlite_session.refresh(escalation)
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    monkeypatch.setattr(scrum_master, "ask_triage", lambda *a, **k: RETRY_ANSWER)

    worker_messages._triage_blocked_task(
        company_row.id, sprint.id, item.id, TRIAGE, escalation.id
    )

    sqlite_session.expire_all()
    decision = sqlite_session.exec(
        select(AgentMessage).where(
            AgentMessage.backlog_item_id == item.id, AgentMessage.kind == "decision"
        )
    ).one()
    assert scrum_master.answered_escalation(decision.body) == escalation.id
    assert scrum_master.decision_for(sqlite_session, item.id)["decision"] == "retry"


# ── Workflow proposals at the retrospective (issue #829, slice 6) ────────────
# ``services/loop/workflow_proposals.py``: a proposal is a claim; the platform
# checks it, stores it as a draft naming its proposer for an Owner, and drops
# what was decided before. Nothing activates it, at autonomy level 3 either.

LEAN = {
    "name": "acme.lean",
    "lifecycle": "work",
    "steps": [
        {"key": "produce", "type": "produce", "after": []},
        {"key": "verify", "type": "verify", "after": ["produce"]},
    ],
}


def _block(definition, why="QA's review sent back nothing this sprint."):
    body = definition if isinstance(definition, str) else json.dumps(definition)
    return f"PROCEDURE role=QA title=x\nbody\nWHY: y\nEND\nWORKFLOW\n{body}\nWHY: {why}\nEND"


@pytest.fixture()
def flows(sqlite_session, company, monkeypatch):
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", True)
    use_engine(monkeypatch, sqlite_session.get_bind())
    # ``_person`` signs a token for the Owner; no route is called here.
    monkeypatch.setattr(auth_tokens, "_configured_key", lambda: "k" * 48)
    company_row, sprint = company
    owner, _ = _person(sqlite_session, company_row.id, "Owner")
    return company_row, sprint, owner


def _proposals(session, company_id):
    return session.exec(
        select(WorkflowDefinition).where(
            WorkflowDefinition.company_id == company_id,
            WorkflowDefinition.proposed_by.is_not(None),
        )
    ).all()


def _actions(session, company_id, action):
    return session.exec(
        select(AuditLog).where(
            AuditLog.company_id == company_id, AuditLog.action == action
        )
    ).all()


def test_only_the_fixed_workflow_block_is_read_and_at_most_one():
    fenced = f"WORKFLOW\n```json\n{json.dumps(LEAN)}\n```\nWHY: w\nEND"
    assert proposals.parse_proposals(fenced)[0]["definition"] == LEAN
    assert proposals.parse_proposals(_block("{not json")) == [
        {"definition": None, "why": "QA's review sent back nothing this sprint."}
    ]
    assert proposals.parse_proposals("WORKFLOW\n{}\nEND") == []  # no WHY
    assert len(proposals.parse_proposals(_block(LEAN) + "\n" + _block(LEAN))) == 1
    # The name and the version do not make two proposals different.
    assert proposals.proposal_sha256({**LEAN, "version": 4}) == (
        proposals.proposal_sha256({**LEAN, "name": "acme.other"})
    )


def test_a_proposal_is_a_draft_naming_its_proposer_for_an_owner_only(
    sqlite_session, flows
):
    company_row, sprint, owner = flows
    procedures_round._propose_workflows(
        company_row.id, sprint.id, _block(LEAN), {"rework_cycles": 3, "summary": "x"}
    )
    (row,) = _proposals(sqlite_session, company_row.id)
    # Autonomy level 3, and still a draft: only an Owner activates.
    assert company_row.autonomy_level == 3 and row.status == "draft"
    assert row.proposed_by == row.created_by == "agent:ScrumMaster"
    # The agent's reason and the platform's numbers never share a field.
    assert row.proposal_claim == "QA's review sent back nothing this sprint."
    assert row.proposal_evidence["sprint_id"] == sprint.id
    assert row.proposal_evidence["retrospective"] == {"rework_cycles": 3}
    assert row.graph_sha256 == workflows.definition_sha256(row.graph)
    (audit,) = _actions(sqlite_session, company_row.id, "workflow_proposed")
    assert audit.agent_id == "agent:ScrumMaster"
    told = sqlite_session.exec(
        select(PersonalNotification.user_id).where(
            PersonalNotification.kind == "workflow_proposed"
        )
    ).all()
    assert told == [owner.id]
    texts = sqlite_session.exec(select(AgentMessage.body)).all()
    assert any("waits for an Owner and is not in force" in t for t in texts)
    assert defs.serialize(row)["proposal_claim"] == row.proposal_claim
    defs.activate(sqlite_session, row, by=owner.email, user_id=owner.id)
    assert sqlite_session.get(WorkflowDefinition, row.id).status == "active"


@pytest.mark.parametrize(
    ("definition", "reason"),
    [
        ("[1, 2]", "not_json"),
        ({**LEAN, "name": "fabrique.default"}, "name_reserved"),
        ({**LEAN, "lifecycle": "sprint_close"}, "lifecycle_later"),
        ({**LEAN, "steps": LEAN["steps"][:1]}, "workflow_invalid"),
    ],
    ids=["not-an-object", "built-in-name", "sprint-close", "no-verify"],
)
def test_a_proposal_the_platform_refuses_is_dropped_with_its_reason(
    sqlite_session, flows, definition, reason
):
    company_row, sprint, _owner = flows
    procedures_round._propose_workflows(
        company_row.id, sprint.id, _block(definition), {}
    )
    assert _proposals(sqlite_session, company_row.id) == []
    (audit,) = _actions(sqlite_session, company_row.id, "workflow_proposal_dropped")
    assert audit.result["reason"].startswith(reason)
    texts = sqlite_session.exec(select(AgentMessage.body)).all()
    assert any(
        t.startswith("A proposed workflow was dropped: " + reason) for t in texts
    )


def test_the_same_steps_as_a_rejected_or_reverted_version_are_dropped(
    sqlite_session, flows
):
    company_row, sprint, owner = flows
    procedures_round._propose_workflows(company_row.id, sprint.id, _block(LEAN), {})
    (first,) = _proposals(sqlite_session, company_row.id)
    defs.reject(sqlite_session, first, by=owner.email)
    # Renamed, the same steps: still what an Owner rejected.
    again = {**LEAN, "name": "acme.renamed"}
    procedures_round._propose_workflows(company_row.id, sprint.id, _block(again), {})
    (audit,) = _actions(sqlite_session, company_row.id, "workflow_proposal_dropped")
    assert audit.result["reason"].startswith("already_decided")
    assert "rejected" in audit.result["reason"]
    reverted = sqlite_session.get(WorkflowDefinition, first.id)
    reverted.status = "reverted"
    sqlite_session.add(reverted)
    sqlite_session.commit()
    assert "reverted" in proposals.already_decided(
        sqlite_session, company_row.id, proposals.proposal_sha256(reverted.graph)
    )
    assert len(_proposals(sqlite_session, company_row.id)) == 1


def test_open_proposals_are_bounded_per_company(sqlite_session, flows, monkeypatch):
    company_row, sprint, _owner = flows
    monkeypatch.setattr(proposals, "MAX_OPEN", 1)
    procedures_round._propose_workflows(company_row.id, sprint.id, _block(LEAN), {})
    other = {**LEAN, "name": "acme.other", "limits": {"rework": 1}}
    procedures_round._propose_workflows(company_row.id, sprint.id, _block(other), {})
    assert len(_proposals(sqlite_session, company_row.id)) == 1
    (audit,) = _actions(sqlite_session, company_row.id, "workflow_proposal_dropped")
    assert audit.result["reason"].startswith("too_many_open")


def test_the_retrospective_request_shows_the_versions_and_the_format(
    sqlite_session, flows, monkeypatch
):
    company_row, sprint, owner = flows
    row = defs.draft(sqlite_session, company_row.id, LEAN, by=owner.email, user_id=None)
    defs.activate(sqlite_session, row, by=owner.email, user_id=owner.id)
    asked = {}

    def ask(_model, _system, request, **_kw):
        asked["request"] = request
        return "NONE"

    monkeypatch.setattr(procedures_round.scrum_master, "ask_model", ask)
    procedures_round._ask_scrum_master_for_procedures(
        company_row.id, sprint.id, {"company_id": company_row.id}
    )
    assert "## Work workflows in force\n- acme.lean v1" in asked["request"]
    assert "Proposals waiting for an Owner: 0 of at most 3." in asked["request"]
    assert "WORKFLOW\n" in asked["request"]
