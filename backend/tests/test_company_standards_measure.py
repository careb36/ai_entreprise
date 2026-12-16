"""A company standards version measured, flagged and never reverted alone
(issue #700, part 3; ``docs/archive/design/COMPANY_STANDARDS.md`` §8, §12
decision 2).

Negative first: rework alone never flags a version; a handful of
``unverifiable`` deliveries does not either (at least 20 are judged); a
version that only removes or loosens standards is never flagged; the
platform never reverts anything: the flagged version stays in force until an
Owner activates the revert draft. Then the flag, the revert draft (a copy of
the version it replaced), the Owners' notice, the audited revert, and the
company's own tolerance, which only a signed-in Owner sets.
"""

from __future__ import annotations

from models import (
    AgentRun,
    AuditLog,
    BacklogItem,
    CompanyStandardSet,
    PersonalNotification,
    Sprint,
    Verification,
)
from services.contracts import company_standards as cs
from services.learning import company_standards_measure as measure
from services.learning import procedures
from services.platform import company_standards_setting as setting
from sod_helpers import _company, _person, auth_on  # noqa: F401 - an autouse fixture
from sqlmodel import select

V1 = b"""format = 1
[[standard]]
id = "ACME-SEC-1"
title = "No env file"
rule = "Never deliver a .env file."
binds = ["*"]
kind = "forbid_path"
files = ["**/.env"]
severity = "blocking"
owner = "SecOps"
"""
V2 = (
    V1
    + b"""
[[standard]]
id = "ACME-SIZE-1"
title = "Small files"
rule = "Files stay short."
binds = ["Developer"]
kind = "max_lines"
limit = 300
files = ["src/**"]
severity = "blocking"
owner = "Architect"
"""
)


def _activate(session, company_id, raw, importer, owner):
    draft = setting.create_draft(
        session,
        company_id,
        raw=raw,
        source_commit="c" * 40,
        source_base="main",
        parsed=cs.parse(raw).as_dict(),
        guard_hashes={},
        baselines={},
        import_refusals=[],
        dry_run={"fails_on_source": []},
        sandbox_seen="",
        by=importer.email,
        user_id=importer.id,
    )
    return setting.activate(
        session, company_id, draft.version, owner, company_sandbox=""
    )


def _setup(session):
    company = _company(session)
    first, _ = _person(session, company.id, "Owner")
    second, headers = _person(session, company.id, "Owner")
    v1 = _activate(session, company.id, V1, first, second)
    v2 = _activate(session, company.id, V2, first, second)
    return company, first, second, headers, v1, v2


def _deliveries(session, company_id, set_id, outcomes):
    """One task-worker run and one verification per outcome, judged by *set_id*."""
    for n, outcome in enumerate(outcomes):
        run = AgentRun(
            company_id=company_id,
            external_ref=f"task-{900000 + set_id * 100 + n}",
            producer="le-fabrique-task-worker",
            artifact_digest="0" * 64,
            artifact_size=0,
        )
        session.add(run)
        session.flush()
        session.add(
            Verification(
                company_id=company_id,
                agent_run_id=run.id,
                verdict="unverifiable" if outcome == "unverifiable" else "verified",
                checks=[
                    {
                        "name": "company_standards",
                        "outcome": outcome,
                        "set": {"set_version_id": set_id},
                        "findings": [],
                        "failed": ["ACME-SIZE-1"] if outcome == "refuted" else [],
                    }
                ],
            )
        )
    session.commit()


# -- The rule, pure ------------------------------------------------------------


def _rows(unverifiable: int, total: int):
    return [{"outcome": "unverifiable"}] * unverifiable + [{"outcome": "pass"}] * (
        total - unverifiable
    )


BASE = {"tasks": 10, "blocked_rate": 0.1, "rework_per_task": 0.2}


def test_rework_alone_never_flags_a_version():
    pinned = {"tasks": 10, "blocked_rate": 0.1, "rework_per_task": 3.0}
    result, reasons, measured = measure.judge(BASE, pinned, _rows(0, 25), 0.2, False)
    assert result == "kept" and reasons == []
    assert measured["pinned"]["rework_per_task"] == 3.0  # Recorded, not a trigger.


def test_a_handful_of_unverifiable_deliveries_is_not_judged():
    result, reasons, _ = measure.judge(BASE, None, _rows(5, 5), 0.2, False)
    assert result is None and reasons == []
    result, reasons, _ = measure.judge(
        BASE, None, _rows(10, procedures.STANDARDS_MIN_DELIVERIES), 0.2, False
    )
    assert result == "flagged" and "unverifiable share 0.5" in reasons[0]


def test_the_blocked_share_flags_and_too_few_numbers_never_keep():
    worse = {"tasks": 10, "blocked_rate": 0.3, "rework_per_task": 0.2}
    assert measure.judge(BASE, worse, [], 0.2, False)[0] == "flagged"
    # Two windows needed for kept; one measured is a running measurement.
    assert measure.judge(BASE, None, _rows(0, 30), 0.2, False)[0] is None
    assert measure.judge({"tasks": 0}, worse, _rows(0, 30), 0.2, False)[0] is None


def test_a_version_that_only_loosens_is_the_owners_decision():
    old = cs.parse(V2).standards
    lowered = [dict(old[0]), {**old[1], "severity": "finding"}]
    assert measure.loosens_only(old[:1], old)
    assert measure.loosens_only(lowered, old)
    assert not measure.loosens_only(old, old)
    assert not measure.loosens_only(old, old[:1])
    raised = [{**s, "severity": "blocking"} for s in lowered]
    assert not measure.loosens_only(raised, lowered)
    worse = {"tasks": 10, "blocked_rate": 0.9, "rework_per_task": 0.2}
    result, reasons, _ = measure.judge(BASE, worse, _rows(25, 25), 0.2, True)
    assert result == "owner_decision" and reasons == []


# -- Flagged, prepared, decided by an Owner ------------------------------------


def test_a_flagged_version_stays_in_force_and_its_revert_waits_for_an_owner(
    sqlite_session, test_client
):
    company, first, second, headers, v1, v2 = _setup(sqlite_session)
    _deliveries(sqlite_session, company.id, v2.id, ["unverifiable"] * 8 + ["pass"] * 14)

    outcomes = measure.evaluate(sqlite_session, company.id)

    sqlite_session.expire_all()
    assert outcomes[0]["result"] == "flagged"
    flagged = sqlite_session.get(CompanyStandardSet, v2.id)
    assert flagged.status == "active" and flagged.result == "flagged"
    assert flagged.measurement["unverifiable"] == 8
    revert = sqlite_session.exec(
        select(CompanyStandardSet).where(CompanyStandardSet.origin == "revert")
    ).one()
    assert revert.status == "draft" and revert.reverts_id == v2.id
    assert bytes(revert.raw) == V1 and revert.sha256 == v1.sha256
    assert revert.imported_by is None and revert.proposed_by.startswith("platform:")
    assert revert.origin_evidence["restores_version"] == v1.version
    notices = sqlite_session.exec(
        select(PersonalNotification).where(
            PersonalNotification.company_id == company.id,
            PersonalNotification.kind == "standards_flagged",
        )
    ).all()
    assert {n.user_id for n in notices} == {first.id, second.id}
    assert sqlite_session.exec(
        select(AuditLog).where(AuditLog.action == "company_standards_flagged")
    ).first()
    # Measured once: a second round decides nothing more.
    assert measure.evaluate(sqlite_session, company.id) == []

    url = f"/v1/companies/{company.id}/standards/versions/{revert.version}/activate"
    response = test_client.post(url, headers=headers)
    assert response.status_code == 200, response.text

    sqlite_session.expire_all()
    assert sqlite_session.get(CompanyStandardSet, v2.id).status == "reverted"
    assert setting.in_force(sqlite_session, company.id).id == revert.id
    reverted = sqlite_session.exec(
        select(AuditLog).where(AuditLog.action == "company_standards_reverted")
    ).one()
    assert reverted.result["from"]["version"] == v2.version
    assert reverted.result["measurement"]["unverifiable"] == 8


def test_a_first_version_is_flagged_with_nothing_to_revert_to(sqlite_session):
    company = _company(sqlite_session)
    first, _ = _person(sqlite_session, company.id, "Owner")
    second, _ = _person(sqlite_session, company.id, "Owner")
    v1 = _activate(sqlite_session, company.id, V1, first, second)
    _deliveries(sqlite_session, company.id, v1.id, ["unverifiable"] * 20)

    outcome = measure.evaluate(sqlite_session, company.id)[0]

    assert outcome["result"] == "flagged" and outcome["revert_draft"] is None
    assert "deactivate" in measure.describe(outcome)
    assert setting.in_force(sqlite_session, company.id).id == v1.id


def test_pinned_tasks_give_the_blocked_share(sqlite_session):
    company, *_rest, v2 = _setup(sqlite_session)
    sprint = Sprint(company_id=company.id, sprint_name="S", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    for status in ("blocked", "done", "done", "done"):
        sqlite_session.add(
            BacklogItem(
                sprint_id=sprint.id,
                title="t",
                status=status,
                company_standard_set_id=v2.id,
            )
        )
    sqlite_session.add(
        BacklogItem(sprint_id=sprint.id, title="other", status="blocked")
    )
    sqlite_session.commit()
    numbers = measure.pinned_numbers(sqlite_session, v2.id, [sprint.id])
    assert numbers["tasks"] == 4 and numbers["blocked_rate"] == 0.25
    assert numbers["claim_gap_rate"] == 0.0  # no task was claimed delivered


def test_pinned_tasks_claimed_and_not_verified_are_their_own_number(sqlite_session):
    """§8: the claimed-not-verified share of the pinned tasks is recorded,
    from the task events, never from the producer's report; another
    version's task does not count."""
    from services.tasks import task_events

    company, *_rest, v1, v2 = _setup(sqlite_session)
    sprint = Sprint(company_id=company.id, sprint_name="S", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    items = []
    for set_id in (v2.id, v2.id, v1.id):
        item = BacklogItem(
            sprint_id=sprint.id,
            title="t",
            status="done",
            company_standard_set_id=set_id,
        )
        sqlite_session.add(item)
        sqlite_session.commit()
        task_events.record(
            sqlite_session, item, "delivered", "Developer", text="done", status="done"
        )
        items.append(item)
    task_events.record(
        sqlite_session,
        items[0],
        "verified",
        "system",
        text="v",
        payload={"verification": "verified"},
    )
    sqlite_session.commit()
    numbers = measure.pinned_numbers(sqlite_session, v2.id, [sprint.id])
    assert numbers["tasks"] == 2 and numbers["claim_gap_rate"] == 0.5


def test_the_scrum_master_sees_the_numbers_and_that_they_never_flag():
    assert measure.retrospective_section(3, None, None) == ""
    text = measure.retrospective_section(
        3,
        None,
        {
            "deliveries": 4,
            "unverifiable": 1,
            "unverifiable_share": 0.25,
            "unverifiable_tolerance": 0.2,
            "min_deliveries": 20,
            "standard_findings_per_delivery": 0.5,
            "refutations": {"ACME-SIZE-1": 2, "ACME-SEC-1": 1},
            "pinned": {
                "tasks": 5,
                "blocked_rate": 0.2,
                "rework_per_task": 1.4,
                "claim_gap_rate": 0.4,
            },
            "blocked_tolerance": 0.1,
        },
    )
    assert "v3" in text and "still measuring" in text
    assert "1 of 4 (share 0.25, tolerance 0.2" in text
    assert "Blocked share of its 5 pinned tasks: 0.2" in text
    info = text.split("never flag a version:")[1]
    assert "Rework per pinned task: 1.4" in info
    assert "not verified: 0.4" in info
    assert "ACME-SEC-1 1, ACME-SIZE-1 2" in info
    before = measure.retrospective_section(
        1, "flagged", {"deliveries": 0, "refutations": {}, "pinned": None}
    )
    assert "(flagged)" in before and "not measured yet" in before
    assert "Refutations per standard: none" in before


def test_the_request_shows_the_version_in_force_and_its_numbers(sqlite_session):
    from services.loop.worker import standards_round

    company, *_rest, v2 = _setup(sqlite_session)
    _deliveries(sqlite_session, company.id, v2.id, ["refuted", "pass"])
    measure.evaluate(sqlite_session, company.id)
    text = standards_round.request_section(sqlite_session, company.id)
    assert "ACME-SEC-1, ACME-SIZE-1" in text
    assert f"Company standards v{v2.version}: the platform's numbers" in text
    assert "ACME-SIZE-1 1" in text
    assert "STANDARD" in text  # the proposal format follows


def test_the_close_measures_before_the_scrum_master_is_asked(monkeypatch):
    import asyncio

    from services.loop.worker import procedures_round, standards_round

    calls: list[str] = []

    async def measured(company_id, sprint_id):
        calls.append("measure")

    async def ran(*args):
        calls.append("drafts")

    monkeypatch.setattr(procedures_round, "_evaluate_procedures", lambda *a: None)
    monkeypatch.setattr(standards_round, "measure_round", measured)
    monkeypatch.setattr(standards_round, "run", ran)
    monkeypatch.setattr(
        procedures_round,
        "_propose_procedures",
        lambda *a: calls.append("ask") or "answer",
    )
    asyncio.run(procedures_round.learn(None, 1, {"company_id": 1}))
    assert calls == ["measure", "ask", "drafts"]


# -- The company's tolerance ---------------------------------------------------


def test_only_a_signed_in_owner_sets_the_tolerance_within_its_range(
    sqlite_session, test_client
):
    company, *_rest, headers, _v1, v2 = _setup(sqlite_session)
    _, manager = _person(sqlite_session, company.id, "Manager")
    url = f"/v1/companies/{company.id}/standards/tolerance"
    assert (
        test_client.put(
            url, json={"unverifiable_tolerance": 0.5}, headers=manager
        ).status_code
        == 403
    )
    assert (
        test_client.put(
            url, json={"unverifiable_tolerance": 0.9}, headers=headers
        ).status_code
        == 422
    )
    response = test_client.put(
        url, json={"unverifiable_tolerance": 0.5}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["measuring"]["unverifiable_tolerance"] == 0.5
    audit = sqlite_session.exec(
        select(AuditLog).where(AuditLog.action == "company_standards_tolerance_set")
    ).one()
    assert audit.result == {"from": None, "to": 0.5}

    _deliveries(sqlite_session, company.id, v2.id, ["unverifiable"] * 8 + ["pass"] * 14)
    sqlite_session.expire_all()
    assert measure.evaluate(sqlite_session, company.id) == []  # 0.36 <= 0.5
    assert sqlite_session.get(CompanyStandardSet, v2.id).result is None

    cleared = test_client.put(
        url, json={"unverifiable_tolerance": None}, headers=headers
    )
    assert cleared.json()["measuring"]["unverifiable_tolerance"] == 0.2


def test_the_baseline_is_fixed_at_activation(sqlite_session, test_client):
    company = _company(sqlite_session)
    first, _ = _person(sqlite_session, company.id, "Owner")
    _second, headers = _person(sqlite_session, company.id, "Owner")
    sprint = Sprint(company_id=company.id, sprint_name="before", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    for status in ("blocked", "done"):
        sqlite_session.add(BacklogItem(sprint_id=sprint.id, title="t", status=status))
    sqlite_session.commit()
    draft = setting.create_draft(
        sqlite_session,
        company.id,
        raw=V1,
        source_commit="c" * 40,
        source_base="main",
        parsed=cs.parse(V1).as_dict(),
        guard_hashes={},
        baselines={},
        import_refusals=[],
        dry_run={"fails_on_source": []},
        sandbox_seen="",
        by=first.email,
        user_id=first.id,
    )
    url = f"/v1/companies/{company.id}/standards/versions/{draft.version}/activate"
    assert test_client.post(url, headers=headers).status_code == 200

    sqlite_session.expire_all()
    row = sqlite_session.get(CompanyStandardSet, draft.id)
    assert row.baseline["sprint_ids"] == [sprint.id]
    assert row.baseline["tasks"] == 2 and row.baseline["blocked_rate"] == 0.5
    # The sprint is reopened and its task unblocked: the baseline does not move.
    sprint.status = "active"
    for item in sqlite_session.exec(
        select(BacklogItem).where(BacklogItem.sprint_id == sprint.id)
    ).all():
        item.status = "done"
        sqlite_session.add(item)
    sqlite_session.add(sprint)
    sqlite_session.commit()
    assert measure._baseline(sqlite_session, row)["blocked_rate"] == 0.5
