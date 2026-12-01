"""Company standard findings on the board (issue #700, decision 10;
``docs/archive/design/COMPANY_STANDARDS.md`` §12 decision 10).

A finding does not refute a delivery, so it is counted as a number of its
own, standard findings per delivery, next to rework and never folded into
it: a procedure is not reverted because findings rose. The count is read
from the Verifier's recorded check only (an excepted finding is not in it),
the sprints' list and the retrospective show it, and QA's review lists each
finding.
"""

from __future__ import annotations

from models import AgentRun, BacklogItem, Company, Sprint, Verification
from services.learning import procedures, retrospective
from services.loop.worker import review_evidence
from services.tasks import standard_findings


def _company(session) -> Company:
    company = Company(company_name="Findings")
    session.add(company)
    session.commit()
    return company


def _sprint(session, company, status="completed") -> Sprint:
    sprint = Sprint(company_id=company.id, sprint_name="S", status=status)
    session.add(sprint)
    session.commit()
    return sprint


def _delivery(session, company, sprint, findings, claims=None):
    """A task, its task-worker run and one verification with *findings*."""
    item = BacklogItem(sprint_id=sprint.id, title="t", status="done")
    session.add(item)
    session.commit()
    run = AgentRun(
        company_id=company.id,
        external_ref=f"task-{item.id}",
        producer="le-fabrique-task-worker",
        artifact_digest="0" * 64,
        artifact_size=0,
        # A producer saying there was no finding is a claim: never read.
        claims=claims,
    )
    session.add(run)
    session.commit()
    session.add(
        Verification(
            company_id=company.id,
            agent_run_id=run.id,
            verdict="verified",
            checks=[
                {
                    "name": "company_standards",
                    "outcome": "pass",
                    "set": {"set_version_id": 1},
                    "findings": findings,
                    "excepted": ["ACME-OLD-1"],
                }
            ],
        )
    )
    session.commit()
    return item


def test_findings_per_delivery_come_from_the_verifier_record_only(sqlite_session):
    company = _company(sqlite_session)
    sprint = _sprint(sqlite_session, company)
    _delivery(
        sqlite_session, company, sprint, ["ACME-UI-1", "ACME-DOC-1"], {"findings": 0}
    )
    _delivery(sqlite_session, company, sprint, [])
    other = _sprint(sqlite_session, company)

    numbers = standard_findings.per_sprint(
        sqlite_session, company.id, [sprint.id, other.id]
    )

    assert numbers[sprint.id] == {"deliveries": 2, "findings": 2, "per_delivery": 1.0}
    assert numbers[other.id] == {"deliveries": 0, "findings": 0, "per_delivery": 0.0}


def test_the_sprints_list_shows_findings_beside_rework(sqlite_session, test_client):
    company = _company(sqlite_session)
    sprint = _sprint(sqlite_session, company)
    _delivery(sqlite_session, company, sprint, ["ACME-UI-1"])

    rows = test_client.get(f"/v1/sprints?company_id={company.id}").json()

    row = next(r for r in rows if r["id"] == sprint.id)
    assert row["standard_findings"] == {
        "deliveries": 1,
        "findings": 1,
        "per_delivery": 1.0,
    }
    assert row["rework"] == 0  # Never folded into rework.


def test_findings_never_revert_a_procedure(sqlite_session):
    company = _company(sqlite_session)
    before = _sprint(sqlite_session, company)
    _delivery(sqlite_session, company, before, [])
    metrics = procedures.board_metrics(sqlite_session, [before.id])
    worse = {**metrics, "standard_findings_per_delivery": 5.0}
    assert metrics["standard_findings_per_delivery"] == 0.0
    assert not procedures._gap_worse(metrics, worse)
    # The revert rule reads rework, blocked and the claim gap, nothing else.
    assert (
        worse["rework_per_task"]
        <= metrics["rework_per_task"] + procedures.REWORK_TOLERANCE
    )


def test_the_retrospective_shows_the_number_apart(sqlite_session):
    company = _company(sqlite_session)
    sprint = _sprint(sqlite_session, company)
    _delivery(sqlite_session, company, sprint, ["ACME-UI-1"])

    metrics = retrospective.build(sqlite_session.get_bind(), sprint.id)

    assert metrics["standard_findings"]["findings"] == 1
    assert "Company standard findings: 1 in 1 deliveries" in retrospective.summary(
        metrics
    )


def test_qa_sees_each_finding_where_the_verifier_found_it():
    check = {
        "name": "company_standards",
        "outcome": "pass",
        "observation": "3 company standard(s) passed; findings: ACME-UI-1",
        "entries": [
            {
                "id": "ACME-UI-1",
                "severity": "finding",
                "outcome": "fail",
                "observation": {"matches": [{"path": "src/a.tsx", "line": 4}]},
            },
            {
                "id": "ACME-DOC-1",
                "severity": "finding",
                "outcome": "fail",
                "excepted": {"id": 3},
                "observation": {"missing": ["CHANGELOG.md"]},
            },
            {"id": "ACME-SEC-1", "severity": "blocking", "outcome": "pass"},
        ],
    }
    text = review_evidence.render("verified", [check], {})
    assert "Company standard findings (they do not refute; review each):" in text
    assert "- ACME-UI-1: src/a.tsx:4" in text
    assert "ACME-DOC-1:" not in text  # Excepted: not a live finding.
