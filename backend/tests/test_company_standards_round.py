"""The company standards round after a sprint closes, and the every-delivery
migration (issue #700, part 3; ``docs/archive/design/COMPANY_STANDARDS.md``
§7, §12 decisions 6, 8 and 9). At the end, the same close's measurement of
work workflow versions (issue #829, ``docs/WORKFLOWS.md`` §3.6, slice 6).

Real git in ``tmp_path`` and the daemon's ``workspace.git.read_at`` behind a
fake NATS, as in ``test_company_standards_import.py``. Negative first: the
ScrumMaster never proposes a ``command`` standard, never brings back a
rejected one, and never puts anything in force; its reason is kept apart
from the retrospective's numbers. Then its draft, which an Owner activates,
and the every-delivery commands written once as a draft of command
standards with the guards the default branch holds, which the delivery then
does not run twice.
"""

from __future__ import annotations

import asyncio

import pytest
from config import settings
from models import (
    AgentMessage,
    AuditLog,
    BacklogItem,
    Company,
    PersonalNotification,
    Sprint,
    TaskWorkflowRun,
    WorkflowDefinition,
)
from services.contracts import company_standards as cs
from services.loop import delivery_suites, workflow_measure
from services.loop import workflow_definitions as defs
from services.loop.worker import procedures_round, standards_round
from services.planning import company_standards_import as importer
from services.planning import every_delivery_migration as migration
from services.platform import company_standards_setting as setting
from services.workspace import stack_roots
from sod_helpers import _person, auth_on  # noqa: F401 - an autouse fixture
from sqlmodel import select
from starlette.concurrency import run_in_threadpool
from test_company_standards_import import _company, _Nats, _write, git
from worker_stages import use_engine

IN_FORCE = b"""format = 1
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
DOC = """id = "ACME-DOC-1"
title = "Changelog with code"
rule = "A change under src changes CHANGELOG.md."
binds = ["Developer"]
kind = "require_together"
when = ["src/**"]
then = ["CHANGELOG.md"]
on = "changed"
severity = "finding"
owner = "TechWriter\""""
RUN = """id = "ACME-RUN-1"
title = "Lint"
rule = "Lint passes."
binds = ["*"]
kind = "command"
command = "python3 scripts/check.py"
guards = ["scripts/check.py"]
severity = "blocking"
owner = "Architect\""""
WHY = "Two tasks shipped code without a changelog line."
RETRO = {
    "rework_cycles": 2,
    "blocked_tasks": 1,
    "blocked_reasons": ["an agent's words"],
}


class _AppNats(_Nats):
    """The fake daemon as the app's NATS client, which the app closes."""

    async def close(self):
        return None


def _answer(body: str) -> str:
    return f"PROCEDURE none\n\nSTANDARD\n{body}\nWHY: {WHY}\nEND\n"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    _write(root, "scripts/check.py", b"print('ok')\n")
    _write(root, "web/package.json", b'{"scripts": {"lint": "eslint ."}}\n')
    _write(root, "src/a.py", b"A = 1\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "app")
    return root


@pytest.fixture
def world(sqlite_session, monkeypatch, repo):
    use_engine(monkeypatch, sqlite_session.get_bind())
    company = _company(sqlite_session, repo)
    importer, _ = _person(sqlite_session, company.id, "Owner")
    owner, headers = _person(sqlite_session, company.id, "Owner")
    draft = setting.create_draft(
        sqlite_session,
        company.id,
        raw=IN_FORCE,
        source_commit="c" * 40,
        source_base="main",
        parsed=cs.parse(IN_FORCE).as_dict(),
        guard_hashes={},
        baselines={},
        import_refusals=[],
        dry_run={"fails_on_source": []},
        sandbox_seen="",
        by=importer.email,
        user_id=importer.id,
    )
    current = setting.activate(
        sqlite_session, company.id, draft.version, owner, company_sandbox=""
    )
    sprint = Sprint(company_id=company.id, sprint_name="S", status="completed")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    return company, current, sprint, headers


def _propose(company, sprint, answer):
    return asyncio.run(
        standards_round.propose(_Nats(), company.id, sprint.id, answer, RETRO)
    )


def _texts(session, company_id):
    return [
        m.body
        for m in session.exec(
            select(AgentMessage).where(AgentMessage.company_id == company_id)
        ).all()
    ]


# -- What the ScrumMaster may not do --------------------------------------------


def test_the_scrum_master_never_proposes_a_command(sqlite_session, world):
    company, _current, sprint, _headers = world
    assert _propose(company, sprint, _answer(RUN)) == []
    assert setting.versions(sqlite_session, company.id)[0].origin == "import"
    assert any("agent_command" in t for t in _texts(sqlite_session, company.id))


def test_a_rejected_proposal_is_not_brought_back(sqlite_session, test_client, world):
    company, _current, sprint, headers = world
    [version] = _propose(company, sprint, _answer(DOC))
    url = f"/v1/companies/{company.id}/standards/versions/{version}/reject"
    assert test_client.post(url, headers=headers).status_code == 200
    assert _propose(company, sprint, _answer(DOC)) == []
    assert any("rejected before" in t for t in _texts(sqlite_session, company.id))


# -- A proposal is a draft an Owner decides --------------------------------------


def test_a_proposal_is_a_draft_that_cites_the_numbers_apart_from_its_reason(
    sqlite_session, test_client, world
):
    company, current, sprint, headers = world

    [version] = _propose(company, sprint, _answer(DOC))

    sqlite_session.expire_all()
    draft = setting.find(sqlite_session, company.id, version)
    assert draft.status == "draft" and draft.origin == "agent"
    assert draft.proposed_by == "agent:ScrumMaster" and draft.imported_by is None
    assert setting.in_force(sqlite_session, company.id).id == current.id
    assert bytes(draft.raw).startswith(IN_FORCE.rstrip())
    assert draft.sha256 == cs.sha256_hex(bytes(draft.raw))
    assert [s["id"] for s in draft.parsed["standards"]] == ["ACME-SEC-1", "ACME-DOC-1"]
    assert draft.source_commit == git(
        _repo_of(sqlite_session, company), "rev-parse", "HEAD"
    )
    assert "fails_on_source" in draft.dry_run
    # The agent's reason is a claim; the evidence holds the platform's numbers only.
    assert draft.origin_claim == WHY
    assert draft.origin_evidence["retrospective"] == {
        "rework_cycles": 2,
        "blocked_tasks": 1,
    }
    assert draft.origin_evidence["base_version"] == current.version
    assert sqlite_session.exec(
        select(PersonalNotification).where(
            PersonalNotification.kind == "standards_proposed"
        )
    ).all()

    response = test_client.post(
        f"/v1/companies/{company.id}/standards/versions/{version}/activate",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert setting.in_force(sqlite_session, company.id).version == version


def _repo_of(session, company):
    from models import ProjectDiscovery

    return session.exec(
        select(ProjectDiscovery.project_path).where(
            ProjectDiscovery.company_id == company.id
        )
    ).first()


# -- The every-delivery migration ------------------------------------------------

COMMANDS = [
    {"command": "python3 scripts/check.py"},
    {"command": "npm run lint", "folder": "web"},
    {"command": "make check"},
]


def test_every_delivery_commands_are_written_once_as_a_draft(
    sqlite_session, test_client, monkeypatch, world
):
    company, current, _sprint, headers = world
    company.stack_profile = {"every_delivery": COMMANDS}
    sqlite_session.add(company)
    sqlite_session.commit()
    monkeypatch.setattr(test_client.app.state, "nats_client", _AppNats(), raising=False)
    _, viewer = _person(sqlite_session, company.id, "Viewer")
    _, manager = _person(sqlite_session, company.id, "Manager")
    url = f"/v1/companies/{company.id}/standards/every_delivery/migrate"
    assert test_client.post(url, headers=viewer).status_code == 403

    response = test_client.post(url, headers=manager)

    assert response.status_code == 202, response.text
    draft = setting.find(sqlite_session, company.id, response.json()["version"])
    assert draft.origin == "every_delivery" and draft.status == "draft"
    assert draft.source_path == "stack_profile.every_delivery"
    standards = {s["id"]: s for s in draft.parsed["standards"]}
    # On top of the set in force: activating the draft removes nothing.
    assert next(iter(standards)) == "ACME-SEC-1"
    assert bytes(draft.raw).startswith(IN_FORCE.rstrip())
    assert draft.origin_evidence["base_version"] == current.version
    assert [g["path"] for g in standards["ED-CMD-1"]["guards"]] == ["scripts/check.py"]
    assert standards["ED-CMD-2"]["folder"] == "web"
    assert set(draft.guard_hashes) == {"scripts/check.py", "web/package.json"}
    # No guard found for `make check`: refused until the Owner writes one.
    assert "command_without_guards" in {r["code"] for r in setting.refusals_of(draft)}
    assert setting.in_force(sqlite_session, company.id).id == current.id
    # Once: the round does not write it again, nor does a second request.
    assert (
        asyncio.run(standards_round.migrate_every_delivery(_Nats(), company.id)) is None
    )
    assert test_client.post(url, headers=manager).status_code == 409
    # Still once when the commands change: the digest differs, the guard holds.
    company.stack_profile = {"every_delivery": [{"command": "make lint"}]}
    sqlite_session.add(company)
    sqlite_session.commit()
    again = test_client.post(url, headers=manager)
    assert again.status_code == 409 and "already migrated" in again.text
    listed = test_client.get(
        f"/v1/companies/{company.id}/standards", headers=headers
    ).json()
    assert listed["every_delivery"]["migrated"] is True
    assert (
        listed["every_delivery"]["deprecation"]
        == stack_roots.EVERY_DELIVERY_DEPRECATION
    )
    assert listed["measuring"]["min_deliveries"] == 20


def _imported(session, company, raw: bytes, by):
    parsed = cs.parse(raw)
    return setting.create_draft(
        session,
        company.id,
        raw=raw,
        source_commit="d" * 40,
        source_base="main",
        parsed=parsed.as_dict(),
        guard_hashes={},
        baselines={},
        import_refusals=[],
        dry_run={"fails_on_source": []},
        sandbox_seen="container",
        by=by.email,
        user_id=by.id,
    )


def test_the_migration_waits_while_the_company_s_own_import_runs_a_command(
    sqlite_session, world
):
    """Slice 7: a company that wrote its every-delivery commands into its
    own file has that import waiting for an Owner; the platform defers its
    own draft, marks nothing migrated, and migrates once the Owner rejected
    the import. A refused import defers nothing."""
    company, _current, _sprint, _headers = world
    company.stack_profile = {"every_delivery": COMMANDS}
    sqlite_session.add(company)
    sqlite_session.commit()
    manager, _ = _person(sqlite_session, company.id, "Manager")
    owner, _ = _person(sqlite_session, company.id, "Owner")
    refused = _imported(
        sqlite_session, company, IN_FORCE + f"\n[[standard]]\n{RUN}\n".encode(), manager
    )
    refused.import_refusals = [{"code": "guard_missing", "message": "x"}]
    sqlite_session.add(refused)
    own = _imported(
        sqlite_session, company, IN_FORCE + f"\n[[standard]]\n{RUN}\n".encode(), manager
    )
    sqlite_session.commit()
    assert setting.refusals_of(own) == []

    assert (
        asyncio.run(standards_round.migrate_every_delivery(_Nats(), company.id)) is None
    )
    assert not migration.migrated(sqlite_session, company.id)
    assert {r.origin for r in setting.versions(sqlite_session, company.id)} == {
        "import"
    }
    with pytest.raises(importer.ImportUnavailable) as refusal:
        asyncio.run(
            run_in_threadpool(
                migration.migrate, sqlite_session, _Nats(), company, COMMANDS
            )
        )
    assert f"v{own.version}" in refusal.value.detail
    assert f"v{refused.version}" not in refusal.value.detail

    setting.reject(sqlite_session, company.id, own.version, owner)
    sqlite_session.commit()
    version = asyncio.run(standards_round.migrate_every_delivery(_Nats(), company.id))
    draft = setting.find(sqlite_session, company.id, version)
    assert draft.origin == "every_delivery"
    assert [e["command"] for e in draft.origin_evidence["every_delivery"]] == [
        e["command"] for e in COMMANDS
    ]


def test_a_command_the_pinned_standards_run_is_not_run_twice(monkeypatch):
    class _Ctx:
        def __init__(self):
            self.sprint = {"id": 1, "item_id": 7}
            self.engine = None
            self.evidence: dict = {}

        def company(self):
            return {"id": 3}

    pin = {
        "set_id": 9,
        "standards": [
            {
                "id": "ED-CMD-1",
                "kind": "command",
                "command": "python3 scripts/check.py",
                "severity": "blocking",
            },
            {
                "id": "ED-CMD-2",
                "kind": "command",
                "command": "npm run lint",
                "folder": "web",
                "severity": "blocking",
            },
        ],
    }
    monkeypatch.setattr(
        delivery_suites.company_standards_delivery, "pinned", lambda *a: pin
    )
    ctx = _Ctx()
    kept = asyncio.run(delivery_suites._not_retired(ctx, COMMANDS))
    assert kept == [{"command": "make check"}]
    assert [r["standard"] for r in ctx.evidence["every_delivery_retired"]] == [
        "ED-CMD-1",
        "ED-CMD-2",
    ]
    # Without the task (an integration run), every command runs.
    ctx.sprint = {"id": 1}
    assert asyncio.run(delivery_suites._not_retired(ctx, COMMANDS)) == COMMANDS


def test_a_command_is_retired_only_by_a_blocking_standard_on_every_delivery(
    monkeypatch,
):
    class _Ctx:
        def __init__(self):
            self.sprint = {"id": 1, "item_id": 7}
            self.engine = None
            self.evidence: dict = {}

        def company(self):
            return {"id": 3}

    base = {"kind": "command", "command": "python3 scripts/check.py"}
    weaker = [
        # Scoped by paths: a delivery outside them would run neither.
        {**base, "id": "ACME-RUN-1", "severity": "blocking", "paths": ["src/**"]},
        # A finding: the legacy command's blocking effect would be lost.
        {**base, "id": "ACME-RUN-2", "severity": "finding"},
        # Another folder.
        {**base, "id": "ACME-RUN-3", "severity": "blocking", "folder": "web"},
    ]
    for standard in weaker:
        pin = {"set_id": 9, "standards": [standard]}
        monkeypatch.setattr(
            delivery_suites.company_standards_delivery, "pinned", lambda *a, p=pin: p
        )
        ctx = _Ctx()
        commands = [{"command": "python3 scripts/check.py"}]
        assert asyncio.run(delivery_suites._not_retired(ctx, commands)) == commands
        assert "every_delivery_retired" not in ctx.evidence


def test_the_same_proposal_is_not_drafted_again_in_a_later_sprint(
    sqlite_session, world
):
    company, _current, sprint, _headers = world
    later = Sprint(company_id=company.id, sprint_name="S2", status="completed")
    sqlite_session.add(later)
    sqlite_session.commit()
    [version] = _propose(company, sprint, _answer(DOC))
    assert _propose(company, later, _answer(DOC)) == []
    assert any("already draft" in t for t in _texts(sqlite_session, company.id))
    draft = setting.find(sqlite_session, company.id, version)
    assert draft.origin_evidence["sprint_id"] == sprint.id  # Provenance kept.
    assert f"sprint {sprint.id}".encode() not in bytes(draft.raw)


# -- Work workflow versions measured at the close (issue #829, slice 6) --------

LEAN = {
    "name": "acme.lean",
    "lifecycle": "work",
    "steps": [
        {"key": "produce", "type": "produce", "after": []},
        {"key": "verify", "type": "verify", "after": ["produce"]},
    ],
}
GOOD = {"tasks": 10, "rework_per_task": 0.2, "blocked_rate": 0.0}
GOOD = {**GOOD, "first_attempt_rate": 0.8}


@pytest.mark.parametrize(
    ("measured", "expected"),
    [
        (None, None),
        ({**GOOD, "tasks": 9, "blocked_rate": 0.9}, "unmeasured"),
        # One task of ten moves a share by the tolerance, never past it.
        ({**GOOD, "blocked_rate": 0.1, "first_attempt_rate": 0.7}, "kept"),
        ({**GOOD, "rework_per_task": 0.5}, "reverted"),
        ({**GOOD, "blocked_rate": 0.2}, "reverted"),
        ({**GOOD, "first_attempt_rate": 0.6}, "reverted"),
    ],
    ids=["window-open", "too-few", "within", "rework", "blocked", "first-attempt"],
)
def test_a_version_is_judged_by_the_design_s_rule(measured, expected):
    assert workflow_measure.judge(GOOD, measured)[0] == expected


def _sprint(session, company, tasks, blocked=0, pin=None):
    """A completed sprint of *tasks*, *blocked* of them blocked, each pinned
    to *pin*; then the close's measurement."""
    sprint = Sprint(company_id=company.id, sprint_name="W", status="completed")
    session.add(sprint)
    session.commit()
    for i in range(tasks):
        status = "blocked" if i < blocked else "done"
        item = BacklogItem(sprint_id=sprint.id, title=f"T{i}", status=status)
        session.add(item)
        session.commit()
        if pin is not None:
            keep = ("company_id", "name", "version", "graph", "graph_sha256")
            fields = {k: getattr(pin, k) for k in keep}
            session.add(
                TaskWorkflowRun(task_id=item.id, definition_id=pin.id, **fields)
            )
    session.commit()
    if pin is not None:
        procedures_round._measure_workflows(company.id, sprint.id)
        session.expire_all()


@pytest.fixture
def flows(sqlite_session, monkeypatch):
    """Two good sprints, then v1 and v2 of a lean workflow, each activated
    by an Owner; v2 replaced v1 and is the version measured."""
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", True)
    use_engine(monkeypatch, sqlite_session.get_bind())
    company = Company(company_name="Flows")
    sqlite_session.add(company)
    sqlite_session.commit()
    owner, _ = _person(sqlite_session, company.id, "Owner")
    for _ in range(2):
        _sprint(sqlite_session, company, 5)
    v1 = defs.draft(sqlite_session, company.id, LEAN, by=owner.email, user_id=None)
    defs.activate(sqlite_session, v1, by=owner.email, user_id=owner.id)
    v2 = defs.draft(
        sqlite_session, company.id, LEAN, by=owner.email, user_id=None, revises=v1
    )
    defs.activate(sqlite_session, v2, by=owner.email, user_id=owner.id)
    return company, owner, v1.id, v2


def _audits(session, action):
    return session.exec(select(AuditLog).where(AuditLog.action == action)).all()


def test_a_clearly_worse_version_is_reverted_to_the_one_an_owner_activated(
    sqlite_session, flows
):
    company, owner, v1, v2 = flows
    assert v2.replaced_id == v1 and v2.baseline["tasks"] == 10
    assert v2.baseline["first_attempt_rate"] == 1.0
    for _ in range(2):
        _sprint(sqlite_session, company, 5, blocked=2, pin=v2)
    measured = sqlite_session.get(WorkflowDefinition, v2.id)
    assert measured.status == "reverted" and measured.result == "reverted"
    assert measured.measurement["tasks"] == 10
    assert measured.measurement["blocked_rate"] == 0.4
    restored = sqlite_session.get(WorkflowDefinition, v1)
    assert restored.status == "active" and restored.result == "restored"
    assert restored.activated_by == defs.PLATFORM
    (audit,) = _audits(sqlite_session, "workflow_reverted")
    assert audit.agent_id == defs.PLATFORM and audit.result["restored_version"] == 1
    told = sqlite_session.exec(
        select(PersonalNotification.user_id).where(
            PersonalNotification.kind == "workflow_reverted"
        )
    ).all()
    assert told == [owner.id]
    texts = _texts(sqlite_session, company.id)
    assert any("is reverted by the numbers" in t for t in texts)
    # Decided once, and the version restored is not measured again.
    _sprint(sqlite_session, company, 1, blocked=1, pin=v2)
    assert len(_audits(sqlite_session, "workflow_reverted")) == 1


def test_a_version_with_nothing_the_platform_may_restore_is_flagged_and_stays(
    sqlite_session, flows
):
    company, _owner, v1, v2 = flows
    # v1 altered at rest: the platform never restores what it cannot vouch for.
    stored = sqlite_session.get(WorkflowDefinition, v1)
    stored.graph = {**stored.graph, "limits": {"rework": 1}}
    sqlite_session.add(stored)
    sqlite_session.commit()
    for _ in range(2):
        _sprint(sqlite_session, company, 5, blocked=3, pin=v2)
    row = sqlite_session.get(WorkflowDefinition, v2.id)
    assert row.status == "active" and row.result == "flagged"
    assert any("not reverted" in r for r in row.measurement["reasons"])
    assert sqlite_session.get(WorkflowDefinition, v1).status == "retired"


def test_a_running_window_records_numbers_and_a_small_sample_is_unmeasured(
    sqlite_session, flows
):
    company, _owner, _v1, v2 = flows
    _sprint(sqlite_session, company, 3, blocked=3, pin=v2)
    row = sqlite_session.get(WorkflowDefinition, v2.id)
    assert row.result is None and row.measurement["sprints"] == 1
    _sprint(sqlite_session, company, 3, blocked=3, pin=v2)
    row = sqlite_session.get(WorkflowDefinition, v2.id)
    # Six pinned tasks, all blocked: too few to revert an Owner's version.
    assert row.status == "active" and row.result == "unmeasured"
