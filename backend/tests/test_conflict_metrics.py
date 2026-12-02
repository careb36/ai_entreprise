"""A company's merge-conflict metrics, read from its recorded integrations (issue #781, point 7).

``services/release/conflict_metrics.py`` counts conflicts per sprint, the
share resolved without a person and the agent resolutions later held, from
``SprintIntegration`` rows only; reverts are not recorded, so they are
``unmeasured``, never guessed.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from models import Company, Sprint
from models.integration import SprintIntegration
from services.release import conflict_metrics

T0 = datetime(2026, 11, 1, 12, 0, 0)


def _row(sprint_id, status, minutes, *, conflict=None, details=None, row_id=None):
    return SprintIntegration(
        id=row_id,
        company_id=1,
        sprint_id=sprint_id,
        trigger="sprint_closed",
        requested_by="task_worker",
        status=status,
        branch=f"fabrique/sprint-{sprint_id}",
        base="main",
        conflict=conflict,
        details=details,
        created_at=T0 + timedelta(minutes=minutes),
    )


def _note(task_id, status, commit=None):
    note = {
        "resolver": "DevOps (m)",
        "branch": f"fabrique/task-{task_id}",
        "task_id": task_id,
        "files": ["a.py"],
        "status": status,
    }
    if commit:
        note["observed"] = {"commit": commit, "problems": [], "file_checks": []}
    return note


def _conflict(task_id):
    return {"task_id": task_id, "branch": f"fabrique/task-{task_id}", "files": ["a.py"]}


def test_nothing_recorded_measures_nothing():
    result = conflict_metrics.compute(1, [])
    assert result["sprints_integrated"] == 0
    assert result["conflicts"] == 0
    assert result["conflicts_per_sprint"] is None
    assert result["resolved_without_person_share"] is None
    assert result["agent_resolutions"]["held_share"] is None
    assert result["reverted"] == "unmeasured"


def test_conflicts_resolutions_and_their_outcome_are_counted_from_the_rows():
    rows = [
        # Sprint 1: task 2 conflicts, DevOps commits, the suite then passes: kept.
        _row(
            1,
            "conflict",
            0,
            conflict=_conflict(2),
            details={"resolutions": [_note(2, "committed", "c1")]},
        ),
        _row(1, "tests_passed", 1),
        # Sprint 2: task 5 refused, integrated again by hand, still the same conflict.
        _row(
            2,
            "conflict",
            0,
            conflict=_conflict(5),
            details={"resolutions": [_note(5, "refused")]},
        ),
        _row(2, "conflict", 5, conflict=_conflict(5)),
        # Sprint 3: committed, then a conflict on another branch (says nothing),
        # then the suite fails: held.
        _row(
            3,
            "conflict",
            0,
            conflict=_conflict(7),
            details={"resolutions": [_note(7, "committed", "c3")]},
        ),
        _row(
            3,
            "conflict",
            1,
            conflict=_conflict(8),
            details={"resolutions": [_note(8, "checks_failed")]},
        ),
        _row(3, "tests_failed", 2),
        # Sprint 4: committed, then only a running integration: awaiting.
        _row(
            4,
            "conflict",
            0,
            conflict=_conflict(9),
            details={"resolutions": [_note(9, "committed", "c4")]},
        ),
        _row(4, "running", 1),
        # Sprint 5: a clean integration.
        _row(5, "tests_passed", 0),
    ]
    result = conflict_metrics.compute(1, reversed(rows))

    assert result["sprints_integrated"] == 5
    # 2, 5 (once, though recorded twice), 7, 8, 9.
    assert result["conflicts"] == 5
    assert result["conflicts_per_sprint"] == 1.0
    assert result["resolved_without_person"] == 3
    assert result["resolved_without_person_share"] == 0.6
    assert result["agent_attempts"] == {
        "committed": 3,
        "needs_person": 0,
        "refused": 1,
        "unusable": 0,
        "failed": 0,
        "checks_failed": 1,
    }
    agent = result["agent_resolutions"]
    assert (agent["kept"], agent["held"], agent["awaiting"]) == (1, 1, 1)
    assert agent["held_share"] == 0.5
    per_sprint = {s["sprint_id"]: s for s in result["per_sprint"]}
    assert per_sprint[2] == {
        "sprint_id": 2,
        "integrations": 2,
        "conflicts": 1,
        "resolved_without_person": 0,
    }
    assert per_sprint[5]["conflicts"] == 0


def test_the_same_branch_conflicting_again_holds_the_resolution():
    rows = [
        _row(
            1,
            "conflict",
            0,
            conflict=_conflict(2),
            details={"resolutions": [_note(2, "committed", "c1")]},
        ),
        _row(1, "pending", 1),
        _row(1, "conflict", 2, conflict=_conflict(2)),
    ]
    agent = conflict_metrics.compute(1, rows)["agent_resolutions"]
    assert agent["held"] == 1
    assert agent["kept"] == 0


def test_deterministic_resolutions_count_when_recorded_and_are_tolerated_in_any_shape():
    rows = [
        _row(
            1,
            "tests_passed",
            0,
            details={
                "resolved": [
                    {"task_id": 3, "resolver": "union"},
                    {"files": ["x.json"]},
                    "junk",
                ]
            },
        ),
        _row(2, "tests_passed", 0, details={"resolved": "not a list"}),
    ]
    result = conflict_metrics.compute(1, rows)
    assert result["deterministic_resolutions"] == 2
    assert result["conflicts"] == 2
    assert result["resolved_without_person"] == 2
    assert result["resolved_without_person_share"] == 1.0
    assert result["agent_resolutions"]["committed"] == 0


def test_the_endpoint_reads_only_the_companys_integrations(test_client, sqlite_session):
    company = Company(company_name="Conflicts", git_workflow=True)
    other = Company(company_name="Other", git_workflow=True)
    sqlite_session.add_all([company, other])
    sqlite_session.commit()
    sprint = Sprint(company_id=company.id, sprint_name="S", status="completed")
    foreign = Sprint(company_id=other.id, sprint_name="F", status="completed")
    sqlite_session.add_all([sprint, foreign])
    sqlite_session.commit()
    for owner, sprint_row in ((company, sprint), (other, foreign)):
        row = _row(
            sprint_row.id,
            "conflict",
            0,
            conflict=_conflict(2),
            details={"resolutions": [_note(2, "committed", "c")]},
        )
        row.company_id = owner.id
        sqlite_session.add(row)
    sqlite_session.commit()

    response = test_client.get(
        f"/v1/companies/{company.id}/integration/conflict_metrics"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["company_id"] == company.id
    assert body["conflicts"] == 1
    assert body["agent_resolutions"]["awaiting"] == 1
    assert body["measured_from"] == "sprint_integrations"
