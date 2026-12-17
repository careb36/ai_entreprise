"""A sprint conflict resolved by DevOps region by region, verified by the daemon (issue #781).

``services/release/conflict_resolution.py`` asks the DevOps agent for the text
of each conflict region and hands it to the daemon's ``workspace.git.resolve``
(real git here, ``test_git_resolve``); a refusal, an unusable answer or a
failed check leaves the conflict to a person. The integration job integrates
again after a committed resolution (``integration_jobs.resolve_and_retry``).
"""

from __future__ import annotations

import asyncio
import secrets
from types import SimpleNamespace

import pytest
import test_git_workflow
from models import Agent, Company, Procedure, Sprint
from models.integration import SprintIntegration
from services.contracts import roles
from services.management import sod_report
from services.release import (
    conflict_resolution,
    integration,
    integration_jobs,
    resolution_accept,
    resolution_edit,
)
from sod_helpers import _audits, _person

enforcement = test_git_workflow.enforcement

STAGES = [
    {
        "path": "page.py",
        "base": "",
        "ours": "",
        "theirs": "",
        "truncated": False,
        "regions": [
            {
                "ours": "side = True\n",
                "base": "",
                "theirs": "wide = True\n",
                "before": "body",
                "after": "footer",
            }
        ],
    }
]
CONFLICT = {
    "branch": "fabrique/task-2",
    "task_id": 2,
    "files": ["page.py"],
    "stages": STAGES,
}
ANSWER = "=== page.py region 1\nside = True\nwide = True\n=== end\n"


def test_the_answer_is_parsed_region_by_region_or_refused():
    files, why = conflict_resolution.parse(ANSWER, STAGES)
    assert why is None
    assert files == [{"path": "page.py", "regions": ["side = True\nwide = True\n"]}]
    assert conflict_resolution.parse("REFUSE: both rewrite it", STAGES)[1].startswith(
        "the resolver refused"
    )
    assert "not every region" in conflict_resolution.parse("nothing", STAGES)[1]
    twice = ANSWER + ANSWER
    assert "twice" in conflict_resolution.parse(twice, STAGES)[1]
    extra = ANSWER + "=== other.py region 1\nx\n=== end\n"
    assert "not in conflict" in conflict_resolution.parse(extra, STAGES)[1]


def test_only_a_report_with_every_files_regions_is_resolvable():
    assert conflict_resolution.resolvable(CONFLICT)
    assert not conflict_resolution.resolvable({**CONFLICT, "stages": None})
    left_out = {**CONFLICT, "stages": [{"path": "page.py", "left_out": True}]}
    assert not conflict_resolution.resolvable(left_out)
    prompt = conflict_resolution.prompt_for(CONFLICT, [{"task_id": 2, "title": "Wide"}])
    assert (
        "fabrique/task-2" in prompt and "wide = True" in prompt and "#2 Wide" in prompt
    )


def _rows(session):
    company = Company(company_name="Merge")
    session.add(company)
    session.commit()
    session.add(Agent(company_id=company.id, role="DevOps", name="Ops", model="m"))
    sprint = Sprint(company_id=company.id, sprint_name="S", scope_size="S")
    session.add(sprint)
    session.commit()
    row = SprintIntegration(
        company_id=company.id,
        sprint_id=sprint.id,
        trigger="sprint_closed",
        requested_by="task_worker",
        status="conflict",
        branch="fabrique/sprint-9",
        base="",
        repository="/repo",
        conflict=CONFLICT,
    )
    session.add(row)
    session.commit()
    return sprint, row


def _setup(monkeypatch, session, answer, report):
    engine = session.get_bind()
    sent = []
    monkeypatch.setattr(conflict_resolution, "_ask", lambda *a: answer)
    monkeypatch.setattr(
        conflict_resolution.company_models, "resolve", lambda *a: "devops-model"
    )

    async def daemon_request(_nc, subject, body, _timeout):
        sent.append((subject, body))
        return report

    monkeypatch.setattr(
        conflict_resolution.workspace_daemon, "daemon_request", daemon_request
    )
    return engine, sent


def test_a_committed_resolution_is_recorded_with_what_the_daemon_observed(
    monkeypatch, sqlite_session
):
    _sprint, row = _rows(sqlite_session)
    rule = Procedure(
        company_id=row.company_id,
        role=roles.CONFLICT_RESOLVER,
        title="Imports",
        body="Keep both import lists.",
        status="active",
        proposed_by="ScrumMaster",
    )
    sqlite_session.add(rule)
    sqlite_session.commit()
    report = {"ok": True, "commit": "c" * 40, "problems": [], "files": []}
    engine, sent = _setup(monkeypatch, sqlite_session, ANSWER, report)
    asked = []
    monkeypatch.setattr(
        conflict_resolution, "_ask", lambda *a: asked.append(a[3]) or ANSWER
    )
    note = asyncio.run(conflict_resolution.resolve(None, engine, row.id))
    assert note["status"] == "committed" and note["observed"]["commit"] == "c" * 40
    # The resolver procedures in force open the prompt and are named on the note.
    assert asked[0].startswith("## Company procedures for resolving conflicts")
    assert note["procedures"] == [{"id": rule.id, "version": 1}]
    ((subject, body),) = sent
    assert subject == "workspace.git.resolve" and body["merge"] == "fabrique/task-2"
    assert body["files"] == [
        {"path": "page.py", "regions": ["side = True\nwide = True\n"]}
    ]
    sqlite_session.refresh(row)
    assert row.details["resolutions"][0]["resolver"] == "DevOps (devops-model)"


def test_a_refusal_or_failed_checks_leave_it_to_a_person(monkeypatch, sqlite_session):
    _sprint, row = _rows(sqlite_session)
    engine, sent = _setup(monkeypatch, sqlite_session, "REFUSE: unsure", {})
    note = asyncio.run(conflict_resolution.resolve(None, engine, row.id))
    assert note["status"] == "refused" and sent == []
    failed = {
        "ok": False,
        "commit": None,
        "problems": [],
        "files": [
            {
                "path": "page.py",
                "ok": False,
                "problems": ["drops 1 line(s) theirs added"],
            }
        ],
    }
    engine, _sent = _setup(monkeypatch, sqlite_session, ANSWER, failed)
    note = asyncio.run(conflict_resolution.resolve(None, engine, row.id))
    assert note["status"] == "checks_failed"
    assert note["observed"]["file_checks"][0]["problems"]


def test_the_job_integrates_again_only_after_a_commit_and_stops_at_the_limit(
    monkeypatch, sqlite_session
):
    sprint, row = _rows(sqlite_session)
    engine = sqlite_session.get_bind()
    attempts = []

    async def attempt(*_a, **_k):
        attempts.append(1)
        return row  # still in conflict: another region of another task

    monkeypatch.setattr(integration_jobs, "attempt", attempt)
    calls = iter([{"status": "committed"}, {"status": "committed"}, None])

    async def bounded(_nc, _engine, _row_id):
        return next(calls)

    monkeypatch.setattr(conflict_resolution, "resolve", bounded)
    asyncio.run(integration_jobs.resolve_and_retry(None, engine, sprint.id, row))
    assert len(attempts) == 2


DROP = "=== page.py drop theirs\nwide = True\n=== because side replaces it\n"
ONE_SIDE = "=== page.py region 1\nside = True\n=== end\n"


def test_a_named_drop_is_parsed_as_a_claim_for_the_daemon():
    files, why = conflict_resolution.parse(ONE_SIDE + DROP, STAGES)
    assert why is None
    assert files == [
        {
            "path": "page.py",
            "regions": ["side = True\n"],
            "drops": [
                {"side": "theirs", "line": "wide = True", "reason": "side replaces it"}
            ],
        }
    ]
    elsewhere = DROP.replace("page.py", "other.py")
    assert (
        "not in conflict" in conflict_resolution.parse(ONE_SIDE + elsewhere, STAGES)[1]
    )


def test_the_claim_is_kept_apart_from_what_the_daemon_observed(
    monkeypatch, sqlite_session
):
    # Every check held but the resolution drops a line it named: the daemon
    # commits nothing and a person decides, with the proposal in view.
    _sprint, row = _rows(sqlite_session)
    dropped = {"side": "theirs", "line": "wide = True", "reason": "side replaces it"}
    held = {
        "ok": False,
        "held": True,
        "commit": None,
        "problems": [],
        "files": [
            {
                "path": "page.py",
                "ok": True,
                "problems": [],
                "lost": {"theirs": ["wide = True"]},
                "outside_unchanged": True,
                "tests": None,
                "dropped": [dropped],
                "named_not_lost": [],
                "held": True,
            }
        ],
    }
    engine, sent = _setup(monkeypatch, sqlite_session, ONE_SIDE + DROP, held)
    note = asyncio.run(conflict_resolution.resolve(None, engine, row.id))
    assert note["status"] == "needs_person"
    assert sent[0][1]["files"][0]["drops"] == [dropped]
    assert note["claim"] == {
        "files": [{"path": "page.py", "regions": ["side = True\n"]}],
        "drops": [{"path": "page.py", **dropped}],
        "truncated": False,
    }
    (check,) = note["observed"]["file_checks"]
    assert note["observed"]["held"] is True and note["observed"]["commit"] is None
    assert check["outside_unchanged"] is True and check["dropped"] == [dropped]
    # The note's claim and observation never share a field.
    assert not set(note["claim"]) & set(note["observed"])


def test_a_long_proposal_is_kept_up_to_the_cap():
    big = "x" * (conflict_resolution.CLAIM_MAX_CHARS + 1)
    claim = conflict_resolution.claim_of(
        [{"path": "a.py", "regions": ["short\n", big]}]
    )
    assert claim["files"][0]["regions"] == ["short\n", None]
    assert claim["truncated"] is True
    assert conflict_resolution.status_of({"ok": True, "commit": "c"}) == "committed"
    assert conflict_resolution.status_of({"ok": False, "held": True}) == "needs_person"
    assert conflict_resolution.status_of({"ok": False}) == "checks_failed"


# --- a person accepts a held resolution (issue #781, point 5) ----------------

HELD_DROP = {"side": "theirs", "line": "wide = True", "reason": "side replaces it"}
HELD_NOTE = {
    "resolver": "DevOps (m)",
    "branch": "fabrique/task-2",
    "task_id": 2,
    "files": ["page.py"],
    "status": "needs_person",
    "claim": {
        "files": [{"path": "page.py", "regions": ["side = True\n"]}],
        "drops": [{"path": "page.py", **HELD_DROP}],
        "truncated": False,
    },
    "observed": {
        "commit": None,
        "held": True,
        "problems": [],
        "file_checks": [
            {"path": "page.py", "ok": True, "problems": [], "dropped": [HELD_DROP]}
        ],
    },
}
COMMITTED = {"ok": True, "commit": "d" * 40, "problems": [], "files": []}


def test_the_held_proposal_is_resent_as_shown_with_the_observed_drops():
    assert resolution_accept.proposal_of(HELD_NOTE) == [
        {"path": "page.py", "regions": ["side = True\n"], "drops": [HELD_DROP]}
    ]
    assert resolution_accept.observed_drops(HELD_NOTE) == {
        "page.py": [{"side": "theirs", "line": "wide = True"}]
    }
    cut = {**HELD_NOTE, "claim": {**HELD_NOTE["claim"], "truncated": True}}
    assert resolution_accept.proposal_of(cut) is None
    gone = {"files": [{"path": "page.py", "regions": [None]}], "drops": []}
    assert resolution_accept.proposal_of({**HELD_NOTE, "claim": gone}) is None


def _held(session, company, started_by=None, note=HELD_NOTE):
    sprint = Sprint(
        company_id=company.id,
        sprint_name="S",
        scope_size="S",
        started_by_user_id=started_by,
    )
    session.add(sprint)
    session.commit()
    row = SprintIntegration(
        company_id=company.id,
        sprint_id=sprint.id,
        trigger="sprint_closed",
        requested_by="task_worker",
        status="conflict",
        branch=f"fabrique/sprint-{sprint.id}",
        base="",
        repository="/repo",
        conflict=CONFLICT,
        details={"resolutions": [note]},
    )
    session.add(row)
    session.commit()
    return sprint, row


def _accepting(monkeypatch, report):
    sent, attempts = [], []

    async def daemon_request(_nc, subject, body, _timeout):
        sent.append((subject, body))
        return report

    async def attempt(_nc, _engine, sprint_id, **kwargs):
        attempts.append(kwargs)
        return SimpleNamespace(id=999, status="tests_passed")

    monkeypatch.setattr(
        resolution_accept.workspace_daemon, "daemon_request", daemon_request
    )
    monkeypatch.setattr(integration, "attempt", attempt)
    return sent, attempts


def _url(sprint, row, index=0):
    return f"/v1/sprints/{sprint.id}/integration/{row.id}/resolutions/{index}/accept"


@pytest.mark.usefixtures("enforcement")
def test_another_manager_accepts_a_held_resolution_and_it_is_integrated_again(
    monkeypatch, sqlite_session, test_client
):
    company = _company_only(sqlite_session)
    starter, as_starter = _person(sqlite_session, company.id, "Manager")
    other, as_other = _person(sqlite_session, company.id, "Manager")
    _v, as_viewer = _person(sqlite_session, company.id, "Viewer")
    sprint, row = _held(sqlite_session, company, started_by=starter.id)
    sent, attempts = _accepting(monkeypatch, COMMITTED)

    assert test_client.post(_url(sprint, row), headers=as_viewer).status_code == 403
    # The person who started the sprint does not accept its resolution.
    refused = test_client.post(_url(sprint, row), headers=as_starter)
    assert refused.status_code == 403 and "Segregation of duties" in refused.text
    assert sent == [] and _audits(sqlite_session, company.id, "sod_refused")

    done = test_client.post(_url(sprint, row), headers=as_other)
    assert done.status_code == 201, done.text
    assert done.json()["integration"] == {"id": 999, "status": "tests_passed"}
    ((subject, body),) = sent
    assert subject == "workspace.git.resolve" and body["merge"] == "fabrique/task-2"
    assert body["files"][0]["drops"] == [HELD_DROP]
    assert body["accept"] == {
        "by": other.full_name,
        "dropped": {"page.py": [{"side": "theirs", "line": "wide = True"}]},
    }
    assert attempts[0]["requested_by"] == f"human:{other.full_name}"
    sqlite_session.refresh(row)
    (note,) = row.details["resolutions"]
    # DevOps's attempt stays held for a person; the acceptance is kept apart.
    assert note["status"] == "needs_person" and note["claim"] == HELD_NOTE["claim"]
    accepted = note["accepted"]
    assert accepted["status"] == "committed" and accepted["by_user_id"] == other.id
    assert accepted["observed"]["commit"] == "d" * 40 and accepted["sod"] == "separated"
    assert _audits(sqlite_session, company.id, resolution_accept.ACCEPTED)
    # The approval is in the segregation-of-duties report.
    approvals = sod_report.report(sqlite_session, company.id)["approvals"]
    (approval,) = [
        a for a in approvals if a["subject"]["kind"] == "sprint_integration_resolution"
    ]
    assert approval["status"] == "separated"
    # Accepted once: never again.
    assert test_client.post(_url(sprint, row), headers=as_other).status_code == 409


@pytest.mark.usefixtures("enforcement")
def test_only_the_held_resolution_of_the_conflict_waiting_now_is_accepted(
    monkeypatch, sqlite_session, test_client
):
    company = _company_only(sqlite_session)
    _m, as_manager = _person(sqlite_session, company.id, "Manager")
    sent, _attempts = _accepting(monkeypatch, COMMITTED)
    cut = {**HELD_NOTE, "claim": {**HELD_NOTE["claim"], "truncated": True}}
    for note, status in (
        (cut, 409),
        ({**HELD_NOTE, "status": "checks_failed"}, 409),
        ({**HELD_NOTE, "branch": "fabrique/task-7"}, 409),
    ):
        held = _held(sqlite_session, company, note=note)
        assert test_client.post(_url(*held), headers=as_manager).status_code == status
    sprint, row = _held(sqlite_session, company)
    assert test_client.post(_url(sprint, row, 3), headers=as_manager).status_code == 404
    # A later integration: this one is no longer the conflict waiting.
    later = SprintIntegration(
        **{
            k: getattr(row, k)
            for k in ("company_id", "sprint_id", "branch", "base", "repository")
        },
        trigger="manual",
        requested_by="human:x",
        status="conflict",
        conflict=CONFLICT,
    )
    sqlite_session.add(later)
    sqlite_session.commit()
    assert test_client.post(_url(sprint, row), headers=as_manager).status_code == 409
    assert sent == []


@pytest.mark.usefixtures("enforcement")
def test_a_resolution_the_daemon_does_not_commit_stays_held(
    monkeypatch, sqlite_session, test_client
):
    company = _company_only(sqlite_session)
    _m, as_manager = _person(sqlite_session, company.id, "Manager")
    sprint, row = _held(sqlite_session, company)
    moved = {
        "ok": False,
        "held": True,
        "commit": None,
        "problems": ["the lines it drops now differ from those M accepted: page.py"],
        "files": [],
    }
    _sent, attempts = _accepting(monkeypatch, moved)
    done = test_client.post(_url(sprint, row), headers=as_manager)
    assert done.status_code == 201, done.text
    assert done.json()["integration"] is None and attempts == []
    sqlite_session.refresh(row)
    accepted = row.details["resolutions"][0]["accepted"]
    assert accepted["status"] == "not_committed"
    assert accepted["observed"]["problems"] == moved["problems"]
    assert _audits(sqlite_session, company.id, resolution_accept.NOT_COMMITTED)


# --- a person edits the held proposal before accepting it ------------------

EDIT = {"files": [{"path": "page.py", "regions": ["side = True\nwide = True\n"]}]}


def test_an_edit_must_fit_the_held_proposal():
    fit = resolution_edit.edited_files(HELD_NOTE, EDIT["files"], [])
    assert fit == EDIT["files"] and resolution_edit.dropped_of(fit) == {"page.py": []}
    drop = {"path": "page.py", "side": "theirs", "line": "wide = True", "reason": "r"}
    named = resolution_edit.edited_files(HELD_NOTE, EDIT["files"], [drop])
    assert named[0]["drops"] == [
        {"side": "theirs", "line": "wide = True", "reason": "r"}
    ]
    for files, drops in (
        ([{"path": "other.py", "regions": ["x"]}], []),
        ([{"path": "page.py", "regions": ["a", "b"]}], []),
        ([], []),
        (EDIT["files"], [{**drop, "path": "other.py"}]),
        (EDIT["files"], [{**drop, "line": "a\nb"}]),
        (EDIT["files"], [{**drop, "reason": " "}]),
    ):
        with pytest.raises(resolution_edit.EditRefused):
            resolution_edit.edited_files(HELD_NOTE, files, drops)
    # The hash is the platform's, over what it sends.
    assert resolution_edit.record_of(fit, "M")["sha256"] == resolution_edit.sha256(fit)
    assert resolution_edit.sha256(fit) != resolution_edit.sha256(named)


@pytest.mark.usefixtures("enforcement")
def test_a_person_edits_a_held_resolution_and_the_platform_checks_it_again(
    monkeypatch, sqlite_session, test_client
):
    company = _company_only(sqlite_session)
    starter, as_starter = _person(sqlite_session, company.id, "Manager")
    other, as_other = _person(sqlite_session, company.id, "Manager")
    sprint, row = _held(sqlite_session, company, started_by=starter.id)
    lost = {
        "ok": False,
        "commit": None,
        "problems": [],
        "files": [{"path": "page.py", "ok": False, "lost": {"theirs": ["x"]}}],
    }
    sent, attempts = _accepting(monkeypatch, lost)
    # The starter edits no more than accepts; a file the proposal lacks is refused.
    assert (
        test_client.post(
            _url(sprint, row), json={"edit": EDIT}, headers=as_starter
        ).status_code
        == 403
    )
    wrong = {"files": [{"path": "other.py", "regions": ["x"]}]}
    assert (
        test_client.post(
            _url(sprint, row), json={"edit": wrong}, headers=as_other
        ).status_code
        == 422
    )
    assert sent == []

    # An edit that fails the daemon's checks is not committed; what was lost is kept.
    failed = test_client.post(_url(sprint, row), json={"edit": EDIT}, headers=as_other)
    assert failed.status_code == 201 and failed.json()["integration"] is None
    ((_subject, body),) = sent
    assert body["files"] == EDIT["files"]
    assert body["accept"] == {
        "by": other.full_name,
        "dropped": {"page.py": []},
        "edited": True,
    }
    assert body["resolver"] == f"{other.full_name}, editing DevOps (m)'s proposal"
    sqlite_session.refresh(row)
    accepted = row.details["resolutions"][0]["accepted"]
    assert (
        accepted["status"] == "not_committed"
        and accepted["edit"]["by"] == other.full_name
    )
    assert accepted["observed"]["file_checks"][0]["lost"] == {"theirs": ["x"]}
    assert attempts == []

    # Committed: the integration runs again, and the audit names the editor with the platform's hash.
    sent.clear()
    monkeypatch.setattr(
        resolution_accept.workspace_daemon,
        "daemon_request",
        lambda *_a: _done(sent, _a),
    )
    done = test_client.post(_url(sprint, row), json={"edit": EDIT}, headers=as_other)
    assert done.status_code == 201, done.text
    assert done.json()["integration"] == {"id": 999, "status": "tests_passed"}
    sqlite_session.refresh(row)
    (note,) = row.details["resolutions"]
    assert note["claim"] == HELD_NOTE["claim"] and note["status"] == "needs_person"
    edit = note["accepted"]["edit"]
    assert edit["files"] == EDIT["files"] and edit["drops"] == []
    assert edit["sha256"] == resolution_edit.sha256(EDIT["files"])
    (audit, *_rest) = _audits(sqlite_session, company.id, resolution_accept.ACCEPTED)
    details = audit.details if isinstance(audit.details, dict) else {}
    assert details.get("edited_by") == other.full_name
    assert details.get("edit_sha256") == edit["sha256"]


async def _done(sent, args):
    sent.append(args)
    return COMMITTED


def _company_only(session):
    company = Company(company_name=f"Duties {secrets.token_hex(3)}", git_workflow=True)
    session.add(company)
    session.commit()
    return company
