"""A sprint conflict resolved by DevOps region by region, verified by the daemon (issue #781).

``services/release/conflict_resolution.py`` asks the DevOps agent for the text
of each conflict region and hands it to the daemon's ``workspace.git.resolve``
(real git here, ``test_git_resolve``); a refusal, an unusable answer or a
failed check leaves the conflict to a person. The integration job integrates
again after a committed resolution (``integration_jobs.resolve_and_retry``).
"""

from __future__ import annotations

import asyncio

from models import Agent, Company, Procedure, Sprint
from models.integration import SprintIntegration
from services.contracts import roles
from services.release import conflict_resolution, integration_jobs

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
