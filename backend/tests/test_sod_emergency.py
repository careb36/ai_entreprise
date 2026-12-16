"""Emergency changes: the one way past segregation of duties for a release or a
held delivery, approved by another person after the fact (issue #831;
``docs/archive/design/SEGREGATION_OF_DUTIES.md``, (5); COBIT 2019 BAI06.02).

The declaration (a reason, a signed-in person, the cap, another approver),
its reuse, and the after-the-fact approval held to the same ``sod.enforce``
(the declarer and the requesters refused, in every mode, never excepted).
What the report, the access review, the brief, the inbox and the chat show is
in ``test_sod_emergency_reads.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sod_helpers
from chat_fakes import (
    drain_chat_outbox,  # noqa: F401 - an autouse fixture
    held_task,
)
from models import AuditLog, EmergencyChange, SodPolicy, SprintIntegration
from services.platform import api_tokens, emergency_changes, sod
from services.platform.sod import Person, Requester
from sod_helpers import _audits, _company, _person, _started_by
from sqlmodel import select

auth_on = sod_helpers.auth_on

REASON = "The login page is down for every customer; the fix cannot wait."


def _accept(client, company_id, run, headers, reason=REASON):
    return client.post(
        f"/v1/agent_runs/{run.id}/reviews",
        json={
            "company_id": company_id,
            "event": "approve",
            "body": None,
            "emergency_reason": reason,
        },
        headers=headers,
    )


def _held(session, company_id, starter_id):
    item, run = held_task(session, company_id)
    _started_by(session, item, starter_id)
    return item, run


def _rows(session, company_id):
    return session.exec(
        select(EmergencyChange).where(EmergencyChange.company_id == company_id)
    ).all()


@pytest.fixture
def acme(sqlite_session):
    """A company with the sprint's starter and a second Manager."""
    company = _company(sqlite_session)
    starter, starter_h = _person(sqlite_session, company.id, "Manager")
    other, other_h = _person(sqlite_session, company.id, "Manager")
    return {
        "company": company,
        "starter": starter,
        "starter_h": starter_h,
        "other": other,
        "other_h": other_h,
    }


# -- The pure parts ------------------------------------------------------------


def test_the_state_the_deadline_and_the_change_are_pure():
    now = datetime(2026, 12, 8, 12, 0)
    deadline = now + timedelta(hours=72)
    assert emergency_changes.state_of(deadline, None, now) == "pending"
    assert emergency_changes.state_of(deadline, None, deadline + timedelta(1)) == (
        "overdue"
    )
    assert emergency_changes.state_of(deadline, now, deadline + timedelta(1)) == (
        "approved"
    )
    assert not emergency_changes.violates(deadline, now, deadline + timedelta(9))
    assert emergency_changes.violates(deadline, deadline + timedelta(1), now)
    assert emergency_changes.violates(deadline, None, deadline + timedelta(1))
    # An integration's review and its merge are one change.
    assert emergency_changes.change_key("sprint_integration_review", 4) == (
        emergency_changes.change_key("sprint_integration", 4)
    )
    assert emergency_changes.clean(" a\nreason\t here ") == "a reason here"


def test_the_after_the_fact_approval_is_held_in_every_mode_and_never_excepted():
    ana, bruno = Person(1, "ana@example.test"), Person(2, "bruno@example.test")
    declared = [Requester(ana, emergency_changes.DECLARER)]
    for mode in sod.MODES:
        assert sod.held(mode, sod.APPROVE_EMERGENCY)
        assert sod.decide(mode, sod.APPROVE_EMERGENCY, ana, declared, True).outcome == (
            "refused"
        )
        assert sod.decide(
            mode, sod.APPROVE_EMERGENCY, bruno, declared, True
        ).outcome == ("separated")


# -- Declaring one at an approval point ---------------------------------------


def test_the_starter_accepts_a_held_delivery_as_an_emergency(
    sqlite_session, test_client, acme
):
    company, starter = acme["company"], acme["starter"]
    item, run = _held(sqlite_session, company.id, starter.id)

    response = _accept(
        test_client, company.id, run, acme["starter_h"], REASON.replace(";", ";\n\n")
    )

    assert response.status_code == 201, response.text
    sqlite_session.refresh(item)
    assert item.status == "done"
    (row,) = _rows(sqlite_session, company.id)
    assert row.action == sod.ACCEPT_HELD
    assert (row.subject_kind, row.subject_id) == ("task", item.id)
    assert row.reason == REASON  # one line: the blank lines typed are collapsed
    assert row.declared_by_user_id == starter.id
    assert row.requesters[0]["user_id"] == starter.id
    assert row.deadline - row.declared_at == timedelta(hours=72)
    assert row.approved_at is None
    assert _audits(sqlite_session, company.id, "sod_refused") == []
    (declared,) = _audits(sqlite_session, company.id, "sod_emergency_declared")
    assert declared.details["emergency_change_id"] == row.id
    assert declared.result["reason"] == row.reason
    assert row.audit_log_id == declared.id
    (review,) = _audits(sqlite_session, company.id, "run_review_approve")
    assert review.details["sod"] == "emergency"


def test_an_emergency_asked_where_the_rule_does_not_refuse_is_an_ordinary_approval(
    sqlite_session, test_client, acme
):
    company = acme["company"]
    _item, run = _held(sqlite_session, company.id, acme["starter"].id)

    response = _accept(test_client, company.id, run, acme["other_h"])

    assert response.status_code == 201
    assert _rows(sqlite_session, company.id) == []
    (review,) = _audits(sqlite_session, company.id, "run_review_approve")
    assert review.details["sod"] == "separated"


def test_a_reason_too_short_is_refused_before_anything(
    sqlite_session, test_client, acme
):
    company = acme["company"]
    _, run = _held(sqlite_session, company.id, acme["starter"].id)

    response = _accept(test_client, company.id, run, acme["starter_h"], "urgent")

    assert response.status_code == 422
    assert _rows(sqlite_session, company.id) == []


def test_an_api_token_never_declares_an_emergency(sqlite_session, test_client, acme):
    company, starter = acme["company"], acme["starter"]
    item, run = _held(sqlite_session, company.id, starter.id)
    _, raw = api_tokens.create_token(
        sqlite_session,
        company.id,
        "ci",
        starter.email,
        [],
        role="Manager",
        created_by_user_id=starter.id,
    )
    sqlite_session.commit()

    response = _accept(test_client, company.id, run, {"Authorization": f"Bearer {raw}"})

    assert response.status_code == 403
    assert "No emergency change" in response.json()["detail"]
    assert "not an API token" in response.json()["detail"]
    sqlite_session.refresh(item)
    assert item.status == "blocked"
    assert _rows(sqlite_session, company.id) == []
    (refused,) = _audits(sqlite_session, company.id, "sod_refused")
    assert "API token" in refused.result["emergency_refused"]


def test_the_cap_per_period_stops_the_routine_use_of_the_path(
    sqlite_session, test_client, acme
):
    company, starter = acme["company"], acme["starter"]
    sqlite_session.add(SodPolicy(company_id=company.id, emergency_cap=1))
    sqlite_session.commit()
    _, first = _held(sqlite_session, company.id, starter.id)
    second_item, second = _held(sqlite_session, company.id, starter.id)

    assert _accept(test_client, company.id, first, acme["starter_h"]).status_code == 201
    refused = _accept(test_client, company.id, second, acme["starter_h"])

    assert refused.status_code == 403
    assert (
        "used its 1 emergency changes of the last 30 days" in (refused.json()["detail"])
    )
    sqlite_session.refresh(second_item)
    assert second_item.status == "blocked"
    assert len(_rows(sqlite_session, company.id)) == 1
    # Thirty days later the window has room again.
    (row,) = _rows(sqlite_session, company.id)
    row.declared_at -= timedelta(days=31)
    sqlite_session.add(row)
    sqlite_session.commit()
    assert _accept(test_client, company.id, second, acme["starter_h"]).status_code == (
        201
    )


def test_a_cap_of_zero_turns_the_path_off(sqlite_session, test_client, acme):
    company = acme["company"]
    sqlite_session.add(SodPolicy(company_id=company.id, emergency_cap=0))
    sqlite_session.commit()
    _, run = _held(sqlite_session, company.id, acme["starter"].id)

    refused = _accept(test_client, company.id, run, acme["starter_h"])

    assert refused.status_code == 403
    assert "turns emergency changes off" in refused.json()["detail"]


def test_no_emergency_when_nobody_else_could_approve_it_afterwards(
    sqlite_session, test_client
):
    company = _company(sqlite_session)
    alone, alone_h = _person(sqlite_session, company.id, "Owner")
    _, run = _held(sqlite_session, company.id, alone.id)

    refused = _accept(test_client, company.id, run, alone_h)

    assert refused.status_code == 403
    assert "no other person who can approve" in refused.json()["detail"]
    assert _rows(sqlite_session, company.id) == []


def test_only_a_release_or_a_held_delivery_is_an_emergency(sqlite_session, acme):
    company = acme["company"]
    starter = sod.person_of_user_id(sqlite_session, acme["starter"].id)
    policy = sod.policy_of(sqlite_session, company.id)

    row, why = emergency_changes.declare(
        sqlite_session,
        policy,
        sod.APPROVE_SPEC,
        {"kind": "specification", "id": 1},
        starter,
        [Requester(starter, "drafted the specification")],
        REASON,
    )

    assert row is None and "release or a held delivery" in why


def test_a_retry_of_the_same_release_reuses_its_pending_emergency(
    sqlite_session, test_client, acme
):
    company, starter = acme["company"], acme["starter"]
    _, run = _held(sqlite_session, company.id, starter.id)
    url = f"/v1/agent_runs/{run.id}/merge?company_id={company.id}"

    first = test_client.post(
        url, json={"emergency_reason": REASON}, headers=acme["starter_h"]
    )
    again = test_client.post(
        url, json={"emergency_reason": REASON}, headers=acme["starter_h"]
    )

    # Past segregation of duties: what answers now is the merge itself.
    assert first.status_code != 403 and again.status_code != 403
    (row,) = _rows(sqlite_session, company.id)
    assert (row.action, row.subject_kind, row.subject_id) == (
        sod.RELEASE,
        "agent_run",
        run.id,
    )
    assert len(_audits(sqlite_session, company.id, "sod_emergency_declared")) == 1
    assert len(_audits(sqlite_session, company.id, "sod_emergency_applied")) == 1
    assert emergency_changes.used(sqlite_session, company.id) == 1
    # Without a reason the release is refused as before.
    plain = test_client.post(url, headers=acme["starter_h"])
    assert plain.status_code == 403


def test_an_integrations_review_and_merge_are_one_emergency(
    sqlite_session, test_client, acme
):
    company, starter = acme["company"], acme["starter"]
    item, _ = _held(sqlite_session, company.id, starter.id)
    sprint = _started_by(sqlite_session, item, starter.id)
    row = SprintIntegration(
        company_id=company.id,
        sprint_id=sprint.id,
        trigger="sprint_closed",
        requested_by="task_worker",
        status="tests_passed",
        branch=f"fabrique/sprint-{sprint.id}",
        base="main",
    )
    sqlite_session.add(row)
    sqlite_session.commit()
    actor = sod.person_of_user_id(sqlite_session, starter.id)
    requesters = [Requester(actor, "started the sprint")]
    review = {"kind": "sprint_integration_review", "id": row.id}

    outcome = sod.enforce(
        sqlite_session,
        company.id,
        sod.RELEASE,
        review,
        actor,
        requesters,
        emergency_reason=REASON,
    )
    merged = test_client.post(
        f"/v1/sprints/{sprint.id}/integration/merge",
        json={"emergency_reason": REASON},
        headers=acme["starter_h"],
    )

    assert outcome == "emergency" and merged.status_code != 403
    (emergency,) = _rows(sqlite_session, company.id)
    assert emergency.subject_kind == "sprint_integration_review"
    assert len(_audits(sqlite_session, company.id, "sod_emergency_applied")) == 1


# -- The after-the-fact approval ----------------------------------------------


def _approve(client, company_id, change_id, headers, note=None):
    return client.post(
        f"/v1/companies/{company_id}/sod/emergencies/{change_id}/approve",
        json={"note": note},
        headers=headers,
    )


def _declared(sqlite_session, test_client, acme):
    company = acme["company"]
    _, run = _held(sqlite_session, company.id, acme["starter"].id)
    assert _accept(test_client, company.id, run, acme["starter_h"]).status_code == 201
    (row,) = _rows(sqlite_session, company.id)
    return row


def test_the_declarer_cannot_approve_their_own_emergency(
    sqlite_session, test_client, acme
):
    company = acme["company"]
    row = _declared(sqlite_session, test_client, acme)
    # Turning the rule off afterwards does not clear the emergency.
    sqlite_session.add(SodPolicy(company_id=company.id, mode="off"))
    sqlite_session.commit()

    refused = _approve(test_client, company.id, row.id, acme["starter_h"])

    assert refused.status_code == 403
    assert "declared the emergency" in refused.json()["detail"]
    sqlite_session.refresh(row)
    assert row.approved_at is None
    (audit,) = _audits(sqlite_session, company.id, "sod_refused")
    assert audit.details["action"] == sod.APPROVE_EMERGENCY
    assert audit.details["subject"]["covers"] == {"kind": "task", "id": row.subject_id}


def test_a_requester_who_did_not_declare_it_cannot_approve_it(sqlite_session, acme):
    company = acme["company"]
    now = datetime.now(UTC).replace(tzinfo=None)
    row = EmergencyChange(
        company_id=company.id,
        action=sod.RELEASE,
        subject_kind="agent_run",
        subject_id=1,
        reason=REASON,
        requesters=[{"user_id": acme["other"].id, "email": None, "why": "asked"}],
        declared_by=acme["starter"].email,
        declared_by_user_id=acme["starter"].id,
        declared_at=now,
        deadline=now + timedelta(hours=72),
    )
    sqlite_session.add(row)
    sqlite_session.commit()

    with pytest.raises(sod.SodRefused, match="asked"):
        emergency_changes.approve(
            sqlite_session,
            company.id,
            row.id,
            sod.person_of_user_id(sqlite_session, acme["other"].id),
        )


def test_another_manager_approves_it_once_and_on_time(
    sqlite_session, test_client, acme
):
    company = acme["company"]
    row = _declared(sqlite_session, test_client, acme)

    approved = _approve(
        test_client, company.id, row.id, acme["other_h"], "Checked the diff."
    )

    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["state"] == "approved" and body["on_time"] is True
    assert body["violation"] is False
    assert body["approved_by"]["user_id"] == acme["other"].id
    assert body["approval_note"] == "Checked the diff."
    (audit,) = _audits(sqlite_session, company.id, "sod_emergency_approved")
    assert audit.result["on_time"] is True
    sqlite_session.refresh(row)
    assert row.approval_audit_log_id == audit.id
    again = _approve(test_client, company.id, row.id, acme["other_h"])
    assert again.status_code == 409


def test_an_approval_after_the_deadline_is_recorded_late(
    sqlite_session, test_client, acme
):
    company = acme["company"]
    row = _declared(sqlite_session, test_client, acme)
    row.deadline = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
    sqlite_session.add(row)
    sqlite_session.commit()

    approved = _approve(test_client, company.id, row.id, acme["other_h"])

    assert approved.status_code == 200
    assert approved.json()["on_time"] is False
    assert approved.json()["violation"] is True


def test_a_token_or_another_company_never_approves_it(
    sqlite_session, test_client, acme
):
    company = acme["company"]
    row = _declared(sqlite_session, test_client, acme)
    _, raw = api_tokens.create_token(
        sqlite_session,
        company.id,
        "ci",
        acme["other"].email,
        [],
        role="Manager",
        created_by_user_id=acme["other"].id,
    )
    sqlite_session.commit()
    elsewhere = _company(sqlite_session)
    _, stranger_h = _person(sqlite_session, elsewhere.id, "Owner")

    as_token = _approve(
        test_client, company.id, row.id, {"Authorization": f"Bearer {raw}"}
    )
    wrong_company = _approve(test_client, elsewhere.id, row.id, stranger_h)

    assert as_token.status_code == 403
    assert wrong_company.status_code == 404
    sqlite_session.refresh(row)
    assert row.approved_at is None
    assert not sqlite_session.exec(
        select(AuditLog).where(AuditLog.action == "sod_emergency_approved")
    ).all()
