"""A company's merge-conflict metrics, read from its recorded integrations (issue #781, point 7).

``services/release/conflict_metrics.py`` counts conflicts per sprint, the
share resolved without a person and the agent resolutions later held, from
``SprintIntegration`` rows only; reverts from the daemon's ancestry check at
later integrations (``details["ancestry"]``), ``unobserved`` until one ran,
never guessed. A resolver procedure is kept or reverted on these numbers
(``services/loop/worker/resolver_round.py``), never on the board's.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from models import Company, Procedure, Sprint
from models.integration import SprintIntegration
from services.contracts import roles
from services.learning import procedures
from services.loop.worker import resolver_round
from services.release import conflict_metrics, conflict_resolution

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
    assert result["reverted"] == {
        "reverted": 0,
        "in_history": 0,
        "unobserved": 0,
        "share": None,
    }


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


def _ancestry(*entries):
    return {"ancestry": [{"commit": c, "state": s} for c, s in entries]}


def _resolved(sprint_id, *notes):
    task = notes[0]["task_id"]
    return _row(
        sprint_id,
        "conflict",
        0,
        conflict=_conflict(task),
        details={"resolutions": list(notes)},
    )


def test_reverts_are_read_from_the_daemons_ancestry_at_later_integrations():
    c1, c2, c3, c4 = ("1" * 40, "2" * 40, "3" * 40, "4" * 40)
    rows = [
        # Sprint 1: c1 committed; a later integration sees it in the history.
        _resolved(1, _note(2, "committed", c1)),
        _row(1, "tests_passed", 1, details=_ancestry((c1, "in_history"))),
        # Sprint 2: in the history, then a later commit reverts it: the latest decides.
        _resolved(2, _note(3, "committed", c2)),
        _row(2, "tests_passed", 1, details=_ancestry((c2, "in_history"))),
        _row(2, "tests_passed", 2, details=_ancestry((c2, "reverted"))),
        # Sprint 3: c3 gone from the branch (reset); c4 not in the repository: not guessed.
        _resolved(3, _note(4, "committed", c3), _note(5, "committed", c4)),
        _row(
            3,
            "tests_passed",
            1,
            details=_ancestry((c3, "not_in_history"), (c4, "absent")),
        ),
        # Sprint 4: committed, no integration after it.
        _resolved(4, _note(6, "committed", "5" * 40)),
    ]
    reverted = conflict_metrics.compute(1, rows)["reverted"]
    assert reverted == {
        "reverted": 2,
        "in_history": 1,
        "unobserved": 2,
        "share": 0.6667,
    }


def test_the_resolution_commits_are_sent_and_only_the_known_answer_is_kept(
    sqlite_session,
):
    company = Company(company_name="Ancestry", git_workflow=True)
    sqlite_session.add(company)
    sqlite_session.commit()
    sprint = Sprint(company_id=company.id, sprint_name="S", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    first = _resolved(sprint.id, _note(2, "committed", "a" * 40), _note(2, "refused"))
    second = _resolved(
        sprint.id, _note(3, "committed", "b" * 40), _note(3, "committed", "a" * 40)
    )
    second.created_at = T0 + timedelta(minutes=1)
    for row in (first, second):
        row.company_id = company.id
        sqlite_session.add(row)
    sqlite_session.commit()

    assert conflict_metrics.resolution_commits(sqlite_session, sprint.id) == [
        "a" * 40,
        "b" * 40,
    ]
    kept = conflict_metrics.ancestry_details(
        {
            "commit": "c" * 40,
            "ancestry": [
                {"commit": "a" * 40, "state": "reverted", "reverted_by": "d" * 40},
                {"commit": "b" * 40, "state": "verified by the agent"},
                "junk",
            ],
        }
    )
    assert kept == {
        "ancestry": [
            {"commit": "a" * 40, "state": "reverted", "reverted_by": "d" * 40}
        ],
        "ancestry_at": "c" * 40,
    }
    assert conflict_metrics.ancestry_details({"ancestry": "no"}) == {}


# ── A resolver procedure kept or reverted on these numbers ───────────────────


def test_the_verdict_compares_the_resolvers_shares_with_the_boards_tolerance():
    verdict = resolver_round.verdict
    good = {
        "attempts": 4,
        "committed_share": 0.75,
        "held_share": 0.0,
        "reverted_share": 0.0,
    }
    assert verdict(good, {**good, "committed_share": 0.5}) == "reverted"
    assert verdict(good, {**good, "held_share": 0.5}) == "reverted"
    assert verdict(good, {**good, "reverted_share": 0.34}) == "reverted"
    assert verdict(good, {**good, "committed_share": 0.7}) == "kept"
    assert verdict(good, {**good, "committed_share": 1.0}) == "kept"
    # No DevOps attempt in a window, or nothing to divide by: nothing to compare.
    assert verdict({**good, "attempts": 0}, good) == "unmeasured"
    assert verdict(good, {**good, "attempts": 0}) == "unmeasured"
    none = dict.fromkeys(("committed_share", "held_share", "reverted_share"))
    assert verdict({"attempts": 1, **none}, {"attempts": 1, **none}) == "unmeasured"


def _measured_world(session):
    company = Company(company_name="Resolver procedures", git_workflow=True)
    session.add(company)
    session.commit()
    sprints = []
    for _ in range(4):
        sprint = Sprint(company_id=company.id, sprint_name="S", status="completed")
        session.add(sprint)
        session.commit()
        sprints.append(sprint.id)
    older = Procedure(
        company_id=company.id,
        role=roles.CONFLICT_RESOLVER,
        title="Merge imports",
        body="Keep both import lists.",
        status="retired",
        proposed_by="ana@example.com",
    )
    session.add(older)
    session.commit()
    newer = Procedure(
        company_id=company.id,
        role=roles.CONFLICT_RESOLVER,
        title="Merge imports",
        body="Keep only ours.",
        status="active",
        version=2,
        supersedes_id=older.id,
        proposed_by="ScrumMaster",
        baseline={"tasks": 0},
        adopted_after_sprint_id=sprints[1],
    )
    developer = Procedure(
        company_id=company.id,
        role="Developer",
        title="Small",
        body="Split.",
        status="active",
        proposed_by="ScrumMaster",
        baseline={"tasks": 0},
        adopted_after_sprint_id=sprints[1],
    )
    session.add_all([newer, developer])
    # Before adoption every DevOps attempt was committed; after, each was refused.
    for index, (sprint_id, status) in enumerate(
        zip(sprints, ("committed", "committed", "refused", "refused"))
    ):
        row = _resolved(
            sprint_id,
            _note(index + 1, status, "a" * 40 if status == "committed" else None),
        )
        row.company_id = company.id
        session.add(row)
    session.commit()
    return company, older, newer, developer


def test_a_resolver_procedure_under_which_devops_resolved_less_is_reverted(
    sqlite_session,
):
    company, older, newer, developer = _measured_world(sqlite_session)

    decided = resolver_round.evaluate(sqlite_session, company.id)
    # The board's evaluation then never judges it (it has an outcome).
    board = procedures.evaluate(sqlite_session, company.id)

    assert decided == [newer] and newer not in board and developer in board
    assert newer.status == "retired" and newer.outcome["result"] == "reverted"
    assert newer.outcome["measured_by"] == "conflict_metrics"
    assert newer.outcome["conflicts_before"]["committed_share"] == 1.0
    assert newer.outcome["conflicts_after"]["committed_share"] == 0.0
    assert older.status == "active" and older.outcome["result"] == "restored"
    line = resolver_round.describe_outcome(newer)
    assert "reverted" in line and "committed 1.0 → 0.0" in line


def test_the_prompt_opens_with_the_resolver_procedures_and_the_note_names_them(
    sqlite_session,
):
    company, _older, newer, _developer = _measured_world(sqlite_session)
    in_force = conflict_resolution.resolver_procedures(sqlite_session, company.id)
    assert in_force == [newer]  # not the Developer's, not a retired one
    text = conflict_resolution.procedures_text(in_force)
    prompt = conflict_resolution.prompt_for(_conflict(2), None, text)
    assert prompt.startswith("## Company procedures for resolving conflicts")
    assert "### Merge imports (v2)\nKeep only ours." in prompt
    assert conflict_resolution.procedures_text([]) == ""
