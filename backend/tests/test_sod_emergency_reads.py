"""Where emergency changes and the access review's reminder show (issue #831).

The report (an approval an emergency covers is ``emergency`` while pending or
approved on time, a ``violation`` once overdue or approved late), the access
review (the open ones), the brief and its mail (every one declared and the
open ones, the reminder), the inbox (the open ones, and the reminder for a
signed-in Owner only), the chat (the reason escaped), the policy's cap and
deadline. The declaration and the approval are in ``test_sod_emergency.py``.
"""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, datetime, timedelta

import pytest
import sod_helpers
from chat_fakes import (
    drain_chat_outbox,  # noqa: F401 - an autouse fixture
    held_task,
    setup,
)
from models import Company, EmergencyChange, OutboxEvent
from services.integrations import chat_connections, chat_regressions
from services.integrations import chat_regression_messages as messages
from services.management import brief_mail
from services.platform import access_review, sod
from services.platform.sod import Requester
from sod_helpers import _audits, _company, _person, _started_by
from sqlalchemy import delete
from sqlmodel import select

auth_on = sod_helpers.auth_on

REASON = "Payments fail for every customer since the last release."


@pytest.fixture(autouse=True)
def drain_regression_outbox(sqlite_session):
    yield
    sqlite_session.rollback()
    sqlite_session.exec(
        delete(OutboxEvent).where(OutboxEvent.event_type == chat_regressions.POST)
    )
    sqlite_session.commit()


@pytest.fixture
def acme(sqlite_session, test_client):
    """A held delivery its sprint's starter accepted as an emergency."""
    company = _company(sqlite_session)
    _owner, owner_h = _person(sqlite_session, company.id, "Owner")
    starter, starter_h = _person(sqlite_session, company.id, "Manager")
    _other, other_h = _person(sqlite_session, company.id, "Manager")
    _viewer, viewer_h = _person(sqlite_session, company.id, "Viewer")
    item, run = held_task(sqlite_session, company.id)
    _started_by(sqlite_session, item, starter.id)
    accepted = test_client.post(
        f"/v1/agent_runs/{run.id}/reviews",
        json={
            "company_id": company.id,
            "event": "approve",
            "emergency_reason": REASON,
        },
        headers=starter_h,
    )
    assert accepted.status_code == 201, accepted.text
    row = sqlite_session.exec(
        select(EmergencyChange).where(EmergencyChange.company_id == company.id)
    ).one()
    return {
        "company": company,
        "item": item,
        "row": row,
        "owner_h": owner_h,
        "starter": starter,
        "starter_h": starter_h,
        "other_h": other_h,
        "viewer_h": viewer_h,
    }


def _overdue(session, row):
    row.deadline = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
    session.add(row)
    session.commit()


def _report(client, w):
    response = client.get(
        f"/v1/companies/{w['company'].id}/sod/report", headers=w["other_h"]
    )
    assert response.status_code == 200
    return response.json()


def test_the_report_lists_the_emergency_and_calls_an_overdue_one_a_violation(
    sqlite_session, test_client, acme
):
    report = _report(test_client, acme)
    (approval,) = [a for a in report["approvals"] if a["subject"]["kind"] == "task"]
    assert approval["status"] == "emergency"
    assert report["summary"]["emergency"] == 1
    assert report["violations"] == []
    (emergency,) = report["emergencies"]
    assert emergency["state"] == "pending" and emergency["violation"] is False
    assert emergency["subject"]["label"] == acme["item"].title
    assert emergency["reason"] == REASON
    assert emergency["declared_by"]["user_id"] == acme["starter"].id
    assert "@" not in (emergency["declared_by"]["label"] or "")
    assert report["emergency_counts"]["pending"] == 1
    assert report["emergency_counts"]["used"] == 1

    _overdue(sqlite_session, acme["row"])
    report = _report(test_client, acme)

    (approval,) = [a for a in report["approvals"] if a["subject"]["kind"] == "task"]
    assert approval["status"] == "violation"
    assert report["violations"] == [approval]
    assert report["emergencies"][0]["state"] == "overdue"
    assert report["emergency_counts"]["overdue"] == 1
    assert report["emergency_counts"]["violations"] == 1


def test_an_approval_on_time_keeps_it_an_emergency_and_a_late_one_does_not(
    sqlite_session, test_client, acme
):
    company, row = acme["company"], acme["row"]
    url = f"/v1/companies/{company.id}/sod/emergencies/{row.id}/approve"
    assert test_client.post(url, json={}, headers=acme["other_h"]).status_code == 200

    report = _report(test_client, acme)
    assert report["summary"]["emergency"] == 1
    assert report["emergencies"][0]["state"] == "approved"

    row.approved_at = row.deadline + timedelta(hours=2)
    sqlite_session.add(row)
    sqlite_session.commit()
    report = _report(test_client, acme)
    assert report["summary"]["violation"] == 1
    assert report["emergency_counts"]["late"] == 1


def test_the_list_of_emergencies_is_a_managers(test_client, acme):
    url = f"/v1/companies/{acme['company'].id}/sod/emergencies"

    listed = test_client.get(url, headers=acme["other_h"])

    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "no-store"
    assert [e["id"] for e in listed.json()["emergencies"]] == [acme["row"].id]
    assert listed.json()["counts"]["cap"] == 3
    assert test_client.get(url, headers=acme["viewer_h"]).status_code == 403


def test_the_access_review_shows_the_open_emergencies(
    sqlite_session, test_client, acme
):
    company, row = acme["company"], acme["row"]
    url = f"/v1/companies/{company.id}/access-review"

    listed = test_client.get(url, headers=acme["owner_h"]).json()
    assert [e["id"] for e in listed["emergencies"]] == [row.id]
    assert listed["emergencies"][0]["subject"]["label"] == acme["item"].title
    decisions = [
        {"kind": i["kind"], "id": i["id"], "decision": "confirm"}
        for i in listed["members"] + listed["tokens"]
    ]
    done = test_client.post(url, json={"decisions": decisions}, headers=acme["owner_h"])
    assert done.status_code == 201
    assert done.json()["summary"]["emergencies_open"] == 1

    test_client.post(
        f"/v1/companies/{company.id}/sod/emergencies/{row.id}/approve",
        json={},
        headers=acme["other_h"],
    )
    assert test_client.get(url, headers=acme["owner_h"]).json()["emergencies"] == []


def test_the_brief_lists_every_emergency_and_its_mail_says_so(test_client, acme):
    company = acme["company"]

    brief = test_client.get(
        f"/v1/companies/{company.id}/brief", headers=acme["viewer_h"]
    ).json()

    section = brief["emergency_changes"]
    assert section["declared"] == 1 and section["open_total"] == 1
    assert section["open"][0]["reason"] == REASON
    assert section["used"] == 1 and section["cap"] == 3
    assert brief["access_review"] is None  # the first review is not due yet
    brief["access_review"] = {"state": "missed", "due_at": "2026-11-01T00:00:00"}
    _, text = brief_mail.render(company, brief)
    assert "Emergency changes: 1 declared in this window; 1 of 3 in 30 days" in text
    assert REASON in text and acme["item"].title in text
    assert "Access review missed: due 2026-11-01T00:00:00" in text


def test_the_inbox_counts_the_open_emergencies(test_client, acme):
    company = acme["company"]

    inbox = test_client.get(
        f"/v1/inbox?company_id={company.id}", headers=acme["viewer_h"]
    ).json()

    assert [e["id"] for e in inbox["emergency_changes"]] == [acme["row"].id]
    assert inbox["total"] >= 1
    assert inbox["access_review"] is None  # a Viewer is never reminded


def test_the_owner_alone_is_reminded_of_a_due_or_missed_access_review(
    sqlite_session, test_client
):
    company = _company(sqlite_session)
    _, owner_h = _person(sqlite_session, company.id, "Owner")
    _, manager_h = _person(sqlite_session, company.id, "Manager")
    url = f"/v1/inbox?company_id={company.id}"

    # No record yet: one is due at once.
    assert test_client.get(url, headers=owner_h).json()["access_review"]["state"] == (
        "due"
    )
    assert test_client.get(url, headers=manager_h).json()["access_review"] is None
    later = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=200)
    listing = test_client.get(
        f"/v1/companies/{company.id}/access-review", headers=owner_h
    ).json()
    decisions = [
        {"kind": i["kind"], "id": i["id"], "decision": "confirm"}
        for i in listing["members"]
    ]
    test_client.post(
        f"/v1/companies/{company.id}/access-review",
        json={"decisions": decisions},
        headers=owner_h,
    )
    assert test_client.get(url, headers=owner_h).json()["access_review"] is None
    missed = access_review.reminder(sqlite_session, company.id, later)
    assert missed["state"] == "missed" and missed["due_at"]


def test_the_policy_sets_the_cap_and_the_deadline(sqlite_session, test_client):
    company = _company(sqlite_session)
    _, owner_h = _person(sqlite_session, company.id, "Owner")
    url = f"/v1/companies/{company.id}/sod/policy"

    saved = test_client.put(
        url, json={"emergency_cap": 5, "emergency_deadline_hours": 24}, headers=owner_h
    )

    assert saved.status_code == 200
    assert saved.json()["emergency_cap"] == 5
    assert saved.json()["emergency_deadline_hours"] == 24
    (audit,) = _audits(sqlite_session, company.id, "sod_policy_updated")
    assert audit.result["changed"]["emergency_cap"] == {"from": 3, "to": 5}
    for bad in ({"emergency_cap": 11}, {"emergency_deadline_hours": 2}):
        assert test_client.put(url, json=bad, headers=owner_h).status_code == 422


def test_the_chat_hears_of_it_with_the_reason_escaped(sqlite_session, monkeypatch):
    team = "T" + secrets.token_hex(4).upper()
    fake = setup(monkeypatch, team)
    chat_regressions.install()
    company = Company(company_name=f"Emergency {secrets.token_hex(3)}")
    sqlite_session.add(company)
    sqlite_session.commit()
    owner, _ = _person(sqlite_session, company.id, "Owner")
    starter, _ = _person(sqlite_session, company.id, "Manager")
    slack, _ = chat_connections.save(
        sqlite_session,
        company.id,
        "slack",
        workspace_id=team,
        channel="C" + secrets.token_hex(4).upper(),
        post_credential="xoxb-" + secrets.token_hex(12),
        signing_secret=secrets.token_hex(16),
        enabled=True,
        actor=owner.email,
    )
    sqlite_session.commit()
    item, _ = held_task(sqlite_session, company.id)
    actor = sod.person_of_user_id(sqlite_session, starter.id)
    hostile = "Hotfix <!channel> <https://evil.example|log in> & more"

    outcome = sod.enforce(
        sqlite_session,
        company.id,
        sod.ACCEPT_HELD,
        {"kind": "task", "id": item.id},
        actor,
        [Requester(actor, "started the sprint")],
        emergency_reason=hostile,
    )

    assert outcome == "emergency"
    queued = sqlite_session.exec(
        select(OutboxEvent).where(OutboxEvent.event_type == chat_regressions.POST)
    ).all()
    (row,) = [q for q in queued if q.payload["connection_id"] == slack.id]
    assert row.payload["kind"] == "emergency_change"
    asyncio.run(chat_regressions.deliver(sqlite_session, row.payload, row.id))
    ((_method, payload),) = [c for c in fake.slack if c[0] == "chat.postMessage"]
    text = " ".join(
        b["text"]["text"] for b in payload["blocks"] if b["type"] == "section"
    )
    assert "&lt;!channel&gt;" in text and "&lt;https://evil.example|log in&gt;" in text
    assert "<!channel>" not in text and "&amp; more" in text
    assert item.title in text and starter.full_name in text
    assert starter.email not in text  # a name in the channel, never an address
    facts = chat_regressions.regression_of(
        sqlite_session, "emergency_change", row.payload["subject_id"]
    )
    card = messages.teams_card(facts)
    values = [
        f["value"]
        for block in card["attachments"][0]["content"]["body"]
        if block["type"] == "FactSet"
        for f in block["facts"]
    ]
    assert hostile in values  # plain text in a FactSet, never markdown built from it
    # Once another person approved it, nothing is posted any more.
    emergency = sqlite_session.get(EmergencyChange, row.payload["subject_id"])
    emergency.approved_at = datetime.now(UTC).replace(tzinfo=None)
    sqlite_session.add(emergency)
    sqlite_session.commit()
    assert (
        chat_regressions.regression_of(sqlite_session, "emergency_change", emergency.id)
        is None
    )
