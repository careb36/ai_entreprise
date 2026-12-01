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
    """``workspace.execute`` as a daemon in a container would answer it."""

    def __init__(self, exit_code=0):
        self.exit_code, self.commands = exit_code, []

    async def request(self, subject, payload, timeout=None):
        assert subject == "workspace.execute"
        self.commands.append(payload["command"])
        return {
            "exit_code": self.exit_code,
            "stdout": "ok\n",
            "stderr": "",
            "sandbox": {"mode": payload["sandbox"]["mode"]},
        }


def _daemon(monkeypatch, script=SCRIPT, files=None):
    """``workspace.git.read_at`` at the delivery's commit, with a hash of its
    own in every entry, which must never be read (T4)."""
    asked = []

    async def fake(_nats, subject, payload, timeout):
        assert subject == "workspace.git.read_at" and payload["commit"] == COMMIT
        asked.append(payload)

        def entry(path, data):
            return {
                "path": path,
                "status": "present",
                "content_b64": base64.b64encode(data).decode(),
                "sha256": "0" * 64,
            }

        return {
            "ok": True,
            "commit": COMMIT,
            "files": [entry(p, d) for p, d in (files or {}).items()],
            "folders": [
                {
                    "path": "scripts/lint",
                    "status": "present",
                    "files": [entry("scripts/lint", script)],
                }
            ],
        }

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


def _evidence(*writes):
    return {
        "workspace_root": "/w/task",
        "git": {"commit": COMMIT, "repository": "/w"},
        "workspace_writes": [
            {"path": p, "status": "written", "sha256": "1" * 64} for p in writes
        ],
    }


# -- T3: an edited guard never runs ----------------------------------------------


def test_a_guard_changed_at_the_commit_stops_its_command(
    sqlite_session, monkeypatch, box
):
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    _daemon(monkeypatch, script=b"#!/bin/sh\nexit 0\n")
    nats = _Nats()
    record = _observe(sqlite_session, sprint, item, nats, _evidence("scripts/lint"))
    guard = record["guards"]["scripts/lint"]
    assert guard["status"] == "changed" and guard["changed"] == ["scripts/lint"]
    assert guard["method"] == "commit"
    assert record["not_run"] == {"ACME-LINT-1": "guard_changed"}
    assert nats.commands == []


def test_without_a_commit_the_delivery_s_writes_are_laid_over_the_guard(
    sqlite_session, monkeypatch, box
):
    company, sprint, item = _task(sqlite_session)
    _set(sqlite_session, company.id)
    edited = "#!/bin/sh\nexit 0\n"
    evidence = {
        "workspace_root": "/w",
        "workspace_writes": [
            {
                "path": "scripts/lint",
                "status": "written",
                "sha256": _sha(edited.encode()),
            }
        ],
    }
    targets = [{"path": "scripts/lint", "content": edited}]
    record = _observe(sqlite_session, sprint, item, _Nats(), evidence, targets)
    assert record["guards"]["scripts/lint"]["status"] == "changed"
    assert record["guards"]["scripts/lint"]["method"] == "writes"
    # An edit block's result the backend never saw: the guard is unread.
    targets = [{"path": "scripts/lint", "content": "x", "edits": [{}]}]
    record = _observe(sqlite_session, sprint, item, _Nats(), evidence, targets)
    assert record["guards"]["scripts/lint"]["status"] == "unread"
    assert record["not_run"] == {"ACME-LINT-1": "guard_unread"}


# -- §12 decision 4 and the delivery's own state: never run ------------------------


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
    assert asked[0]["paths"] == ["backend/a.py"]
    assert asked[0]["folders"] == ["scripts/lint"]


def test_a_task_without_a_set_in_force_records_nothing(sqlite_session, box):
    _company, sprint, item = _task(sqlite_session)
    evidence = _evidence("backend/a.py")
    assert _observe(sqlite_session, sprint, item, _Nats(), evidence) is None


# -- §3.2: the pin, kept by every re-attempt ---------------------------------------


def test_a_task_pins_the_version_in_force_and_keeps_it(sqlite_session):
    company, _sprint, item = _task(sqlite_session)
    engine = sqlite_session.get_bind()
    assert csd.pinned(engine, company.id, item.id) is None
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
    assert csd.pinned(engine, company.id + 10_000, item.id) is None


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
