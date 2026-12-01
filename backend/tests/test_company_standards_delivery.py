"""A company's standards at a task's start and at its delivery, the loop's
side (issue #700, part 2; ``services/loop/company_standards_delivery.py``;
``docs/archive/design/COMPANY_STANDARDS.md`` §3.2, §3.3, §4, §10 T1, T3, T4,
§12 decisions 4 and 5).

Negative first: a guard the delivery changed stops its command from running;
a sandbox that is not isolated, the delivery tests off, or files not written
never run a command standard; a hash in the daemon's reply is never read (the
backend hashes the bytes). Then the pin, kept by every re-attempt, and the
prompt section. A fake daemon, no network. The Verifier's reading of the
record is in ``test_verification_checks.py``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets

import pytest
import worker_stages
from config import settings
from models import BacklogItem, Company, Sprint
from services.contracts import company_standards as cs
from services.loop import company_standards_delivery as csd
from services.loop.worker import prompt
from services.platform import company_standards_setting as setting

LINT = b"""format = 1
[[standard]]
id = "ACME-LINT-1"
title = "Lint"
rule = "The linter passes."
binds = ["BackendDeveloper"]
kind = "command"
folder = "backend"
command = "make lint"
guards = ["scripts/lint"]
severity = "blocking"
owner = "Architect"

[[standard]]
id = "ACME-SIZE-1"
title = "Small files"
rule = "At most 3 lines."
binds = ["Developer"]
kind = "max_lines"
limit = 3
files = ["backend/**/*.py"]
severity = "blocking"
owner = "Architect"
"""
SCRIPT = b"#!/bin/sh\nruff check .\n"
COMMIT = "c" * 40


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _guards(script: bytes = SCRIPT) -> dict:
    files = {"scripts/lint": _sha(script)}
    return {
        "scripts/lint": {
            "sha256": cs.guard_digest(files),
            "exclude": [],
            "files": files,
        }
    }


def _set(session, company_id, status="active"):
    row = setting.create_draft(
        session,
        company_id,
        raw=LINT,
        source_commit="a" * 40,
        source_base="main",
        parsed=cs.parse(LINT).as_dict(),
        guard_hashes=_guards(),
        baselines={},
        import_refusals=[],
        dry_run={},
        sandbox_seen="container",
        by="manager@example.test",
        user_id=None,
    )
    row.status = status
    session.add(row)
    session.commit()
    return row


def _task(session):
    company = Company(company_name=f"Pin {secrets.token_hex(3)}")
    session.add(company)
    session.commit()
    sprint = Sprint(company_id=company.id, sprint_name="S", status="active")
    session.add(sprint)
    session.commit()
    item = BacklogItem(sprint_id=sprint.id, title="Do it")
    session.add(item)
    session.commit()
    return company, sprint, item


class _Nats:
    """``workspace.execute`` as a daemon answers it, in the mode it applied."""

    def __init__(self, exit_code=0, applied=None):
        self.exit_code, self.applied, self.commands = exit_code, applied, []

    async def request(self, subject, payload, timeout=None):
        assert subject == "workspace.execute"
        self.commands.append(payload["command"])
        mode = self.applied or payload["sandbox"]["mode"]
        return {
            "exit_code": self.exit_code,
            "stdout": "ok\n",
            "stderr": "",
            "sandbox": {"mode": mode},
        }


def _entry(path, data):
    return {
        "path": path,
        "status": "present",
        "content_b64": base64.b64encode(data).decode(),
        "sha256": "0" * 64,  # a hash of the daemon's own, never read (T4)
    }


def _daemon(
    monkeypatch, script=SCRIPT, files=None, disk=None, floor="", old=False, after=None
):
    """``workspace.git.read_at``: at the delivery's commit (*script*), and of
    the working tree (*disk*, default the same; *after*: what the disk holds
    from the second working-tree read on). *old*: a daemon that ignores
    ``worktree`` and reads the default branch."""
    asked = []

    async def fake(_nats, subject, payload, timeout):
        assert subject == "workspace.git.read_at"
        asked.append(payload)
        tree = payload.get("worktree") is True
        if tree and old:
            return {"ok": True, "commit": "d" * 40, "files": [], "folders": []}
        reads = sum(1 for p in asked if p.get("worktree"))
        body = (
            script if not tree else (after if after and reads > 1 else disk or script)
        )
        folders = [
            {"path": g, "status": "present", "files": [_entry(g, body)]}
            for g in payload["folders"]
        ]
        reply = {
            "ok": True,
            "files": [_entry(p, d) for p, d in (files or {}).items()],
            "folders": folders,
            "sandbox_required": floor,
        }
        reply.update({"worktree": True, "commit": None} if tree else {"commit": COMMIT})
        return reply

    monkeypatch.setattr(csd.workspace_daemon, "daemon_request", fake)
    return asked


@pytest.fixture()
def box(monkeypatch):
    mode = {"mode": "container"}

    async def sandbox_box(_ctx):
        return dict(mode), None

    monkeypatch.setattr(csd.delivery_commands, "sandbox_box", sandbox_box)
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", True)
    return mode


def _observe(session, sprint, item, nats, evidence, targets=(), written="pass"):
    asyncio.run(
        csd.observe(
            nats,
            session.get_bind(),
            {"id": sprint.id, "company_id": sprint.company_id},
            item.id,
            evidence,
            list(targets),
            written,
        )
    )
    return evidence.get("company_standards")


def _evidence(*writes, commit=True, status="written"):
    out = {
        "workspace_root": "/w/task",
        "workspace_writes": [
            {"path": p, "status": status, "sha256": "1" * 64} for p in writes
        ],
    }
    if commit:
        out["git"] = {"commit": COMMIT, "repository": "/w"}
    return out


EDITED = b"#!/bin/sh\nexit 0\n"


# -- T3: an edited guard never runs ----------------------------------------------


def test_a_guard_changed_at_the_commit_stops_its_command(
    sqlite_session, monkeypatch, box
):
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch, script=EDITED, disk=SCRIPT)
    nats = _Nats()
    record = _observe(sqlite_session, sprint, item, nats, _evidence("scripts/lint"))
    guard = record["guards"]["scripts/lint"]
    assert guard["status"] == "changed" and guard["changed"] == ["scripts/lint"]
    assert record["not_run"] == {"ACME-LINT-1": "guard_changed"}
    assert nats.commands == []


def test_a_guard_the_tests_replaced_on_disk_stops_its_command(
    sqlite_session, monkeypatch, box
):
    """#790 finding 3: the commit holds the activated script, the delivery's
    tests replaced it on the writable worktree without committing."""
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch, script=SCRIPT, disk=EDITED)
    nats = _Nats()
    record = _observe(sqlite_session, sprint, item, nats, _evidence("backend/a.py"))
    assert record["guards"]["scripts/lint"]["status"] == "changed"
    assert record["not_run"] == {"ACME-LINT-1": "guard_changed"}
    assert nats.commands == []


def test_a_guard_changed_between_the_observation_and_the_run_stops_it(
    sqlite_session, monkeypatch, box
):
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch, after=EDITED)
    nats = _Nats()
    record = _observe(sqlite_session, sprint, item, nats, _evidence("backend/a.py"))
    assert record["not_run"] == {"ACME-LINT-1": "guard_changed"}
    assert nats.commands == []


def test_without_a_commit_the_guards_are_read_from_the_working_tree(
    sqlite_session, monkeypatch, box
):
    """#790 finding 4: a guard an earlier unverifiable delivery left changed on
    disk, untouched by this one, is seen; an older daemon that would read the
    default branch instead is refused: unread, never run."""
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch, disk=EDITED)
    nats = _Nats()
    evidence = _evidence("backend/a.py", commit=False)
    record = _observe(sqlite_session, sprint, item, nats, evidence)
    assert record["guards"]["scripts/lint"]["status"] == "changed"
    _daemon(monkeypatch, old=True)
    evidence = _evidence("backend/a.py", commit=False)
    record = _observe(sqlite_session, sprint, item, nats, evidence)
    assert record["guards"]["scripts/lint"]["status"] == "unread"
    assert record["not_run"] == {"ACME-LINT-1": "guard_unread"}
    assert nats.commands == []


# -- §12 decision 4 and the delivery's own state ------------------------------------


def test_never_on_the_host_nor_with_the_tests_off_nor_unwritten_files(
    sqlite_session, monkeypatch, box
):
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch)
    box["mode"] = "host"
    nats = _Nats()
    record = _observe(sqlite_session, sprint, item, nats, _evidence("backend/a.py"))
    assert record["not_run"]["ACME-LINT-1"].startswith("host_sandbox")
    box["mode"] = "container"
    record = _observe(
        sqlite_session, sprint, item, nats, _evidence("backend/a.py"), written="x"
    )
    assert "not written" in record["not_run"]["ACME-LINT-1"]
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", False)
    record = _observe(sqlite_session, sprint, item, nats, _evidence("backend/a.py"))
    assert "DELIVERY_TESTS_ENABLED" in record["not_run"]["ACME-LINT-1"]
    assert nats.commands == []


def test_a_host_request_runs_when_the_daemon_s_floor_isolates_it(
    sqlite_session, monkeypatch, box
):
    """#790 finding 9: the effective mode decides; the reply's mode is kept
    for the Verifier to judge again."""
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch, floor="container")
    box["mode"] = "host"
    nats = _Nats(applied="container")
    record = _observe(sqlite_session, sprint, item, nats, _evidence("backend/a.py"))
    assert nats.commands == ["cd backend && make lint"]
    assert record["runs"]["ACME-LINT-1"]["sandbox"] == {"mode": "container"}


def test_a_deletion_alone_makes_a_scoped_command_apply(
    sqlite_session, monkeypatch, box
):
    """#790 finding 2, the loop's side: deleting backend/a.py touches backend/**."""
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch)
    nats = _Nats()
    evidence = _evidence("backend/a.py", status="deleted")
    _observe(sqlite_session, sprint, item, nats, evidence)
    assert nats.commands == ["cd backend && make lint"]


def test_a_pin_that_cannot_be_read_is_recorded_not_dropped(
    sqlite_session, monkeypatch, box
):
    """#790 finding 5: the Verifier then reads it as unverifiable and held."""
    _company, sprint, item = _task(sqlite_session)

    def broken(*_args):
        raise RuntimeError("database gone")

    monkeypatch.setattr(csd, "pinned", broken)
    record = _observe(sqlite_session, sprint, item, _Nats(), _evidence("a.py"))
    assert record == {
        "set_id": None,
        "error": "the pin could not be read (RuntimeError)",
    }


def test_an_unsafe_folder_never_reaches_the_shell(sqlite_session, monkeypatch, box):
    """#790 finding 7: refused at import, refused again at run, and quoted."""
    from services.workspace import stack_roots

    payload = "backend; true #"
    parsed = cs.parse(
        LINT.replace(b'folder = "backend"', b'folder = "backend; true #"')
    )
    assert [r["code"] for r in parsed.refusals] == ["unsafe_folder"]
    assert stack_roots.in_folder("false", payload) == "cd 'backend; true #' && false"
    company, sprint, item = _task(sqlite_session)
    row = _set(sqlite_session, company.id)
    standards = [dict(s) for s in row.parsed["standards"]]
    standards[0]["folder"] = payload  # a record written before the refusal
    row.parsed = {**row.parsed, "standards": standards}
    sqlite_session.add(row)
    sqlite_session.commit()
    _daemon(monkeypatch)
    nats = _Nats()
    record = _observe(sqlite_session, sprint, item, nats, _evidence("backend/a.py"))
    assert record["not_run"]["ACME-LINT-1"].startswith("unsafe_folder")
    assert nats.commands == []


# -- T1/T4: the run in the sandbox, and the bytes hashed here ----------------------


def test_a_command_runs_in_its_folder_in_the_sandbox_and_bytes_are_hashed_here(
    sqlite_session, monkeypatch, box
):
    company, sprint, item = _task(sqlite_session)
    row = _set(sqlite_session, company.id)
    body = b"a\nb\nc\nd\n"
    asked = _daemon(monkeypatch, files={"backend/a.py": body})
    nats = _Nats(exit_code=0)
    # An edit block: the backend does not know the bytes, so it reads them.
    targets = [{"path": "backend/a.py", "content": "x", "edits": [{}]}]
    evidence = _evidence("backend/a.py")
    record = _observe(sqlite_session, sprint, item, nats, evidence, targets)
    assert record["set_id"] == row.id and record["sha256"] == row.sha256
    assert record["guards"]["scripts/lint"]["status"] == "same"
    assert nats.commands == ["cd backend && make lint"]
    run = record["runs"]["ACME-LINT-1"]
    assert run["exit_code"] == 0 and run["sandbox"] == {"mode": "container"}
    assert run["output_sha256"] == _sha(b"ok\n")
    read = record["read"]["backend/a.py"]
    assert read["sha256"] == _sha(body) != "0" * 64  # never the daemon's hash
    assert asked[0]["paths"] == ["backend/a.py"] and asked[0]["commit"] == COMMIT
    assert asked[0]["folders"] == ["scripts/lint"]
    assert asked[1]["worktree"] is True and asked[2]["folders"] == ["scripts/lint"]


def test_a_file_the_autofix_changed_is_read_again_not_taken_from_the_write(
    sqlite_session, monkeypatch, box
):
    """#790 finding 1, the loop's side."""
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    sent = "a\n"
    fixed = b"a\nb\nc\nd\n"
    _daemon(monkeypatch, files={"backend/a.py": fixed})
    evidence = _evidence()
    evidence["workspace_writes"] = [
        {"path": "backend/a.py", "status": "written", "sha256": _sha(sent.encode())}
    ]
    evidence["autofix"] = {"fixed": ["backend/a.py"], "commit": COMMIT}
    targets = [{"path": "backend/a.py", "content": sent}]
    record = _observe(sqlite_session, sprint, item, _Nats(), evidence, targets)
    assert record["read"]["backend/a.py"]["sha256"] == _sha(fixed)


def test_a_task_without_a_set_in_force_records_nothing(sqlite_session, box):
    _company, sprint, item = _task(sqlite_session)
    evidence = _evidence("backend/a.py")
    assert _observe(sqlite_session, sprint, item, _Nats(), evidence) is None


# -- §3.2: the pin, settled once and kept ------------------------------------------


def test_a_task_pins_the_version_in_force_and_keeps_it(sqlite_session):
    company, _sprint, item = _task(sqlite_session)
    engine = sqlite_session.get_bind()
    first = _set(sqlite_session, company.id)
    pin = csd.pinned(engine, company.id, item.id)
    assert pin["set_id"] == first.id and pin["pin"] == "pinned"
    first.status = "superseded"
    sqlite_session.add(first)
    sqlite_session.commit()
    second = _set(sqlite_session, company.id)
    again = csd.pinned(engine, company.id, item.id)
    assert again["set_id"] == first.id != second.id and again["pin"] == "kept"
    sqlite_session.refresh(item)
    assert item.company_standard_set_id == first.id
    # Another company's version is never read through a pin.
    assert csd.pinned(engine, company.id + 10_000, item.id)["error"]


def test_a_task_started_with_no_set_stays_with_the_catalogue(
    sqlite_session, monkeypatch, box
):
    """#790 finding 10: a set activated after the task started is not its."""
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    company, sprint, item = _task(sqlite_session)
    text = prompt._load_procedures_context(company.id, "BackendDeveloper", item.id)
    assert "## Company standards" not in text  # started: none in force
    _set(sqlite_session, company.id)  # an Owner activates one afterwards
    engine = sqlite_session.get_bind()
    assert csd.pinned(engine, company.id, item.id) is None
    assert _observe(sqlite_session, sprint, item, _Nats(), _evidence("a.py")) is None
    sqlite_session.refresh(item)
    assert item.company_standard_set_id is None
    assert item.company_standards_pinned_at is not None
    # A task that had not started takes the version in force.
    other = BacklogItem(sprint_id=sprint.id, title="Later")
    sqlite_session.add(other)
    sqlite_session.commit()
    assert csd.pinned(engine, company.id, other.id)["pin"] == "pinned"


# -- §3.3: the prompt section ------------------------------------------------------


def test_the_prompt_has_the_pinned_standards_between_catalogue_and_procedures(
    sqlite_session, monkeypatch
):
    worker_stages.use_engine(monkeypatch, sqlite_session.get_bind())
    company, _sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    text = prompt._load_procedures_context(company.id, "BackendDeveloper", item.id)
    assert text.index("## Quality standards") < text.index("## Company standards")
    assert "ACME-LINT-1 Lint [checked]" in text and "ACME-SIZE-1" in text
    qa = prompt._load_procedures_context(company.id, "QA", item.id)
    assert "## Company standards" not in qa
    sqlite_session.refresh(item)
    assert item.company_standard_set_id is not None  # pinned when it started


def test_guard_state_is_pure_and_names_the_files_that_differ():
    activated = _guards()["scripts/lint"]
    same = csd.guard_state(activated, {"scripts/lint": _sha(SCRIPT)}, "commit")
    assert same["status"] == "same" and same["changed"] == []
    added = {"scripts/lint": _sha(SCRIPT), "scripts/extra": "e" * 64}
    assert csd.guard_state(activated, added, "commit")["changed"] == ["scripts/extra"]
    assert csd.guard_state(activated, {}, "commit")["status"] == "changed"
    assert csd.guard_state(activated, None, "commit")["status"] == "unread"
    assert csd.combined([same, {"status": "unread"}])["status"] == "unread"
    assert csd.combined([])["status"] == "unread"
