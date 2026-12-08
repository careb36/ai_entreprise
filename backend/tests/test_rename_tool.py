"""The Developer's rename and folder deletion through the toolbox, the worker and the Verifier.

Issue #832, design in ``docs/design/move-and-delete-files.md``. Each tool is
offered only where edits may go and when every daemon announces what it
needs; each call is an observation with the daemon's hashes; at close a
rename comes back as the source's deletion and the target's text, and a
folder that existed before the session as a ``delete_folder`` entry; the
worker delivers them, the daemon removes the emptied folder last, and the
evidence records it. The daemon's functions run for real against ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import hashlib

import agent_tools_helpers
import worker_stages
from agent_tools_helpers import _call, _DaemonOverNATS, _Requester
from config import settings
from models.agent_run import AgentRun, Verification
from models.company import Company, ProjectDiscovery
from models.sprint import BacklogItem, Sprint
from services.evidence.verification import evaluate_workspace_writes
from services.loop.worker import deliver as worker_deliver
from services.tools import (
    developer_tool_schemas,
    developer_tools,
    tool_history,
    workspace_edits,
)
from services.workspace import daemon_liveness
from sqlmodel import select

daemon = agent_tools_helpers.daemon
project = agent_tools_helpers.project

TESTS = "".join(f"def test_{i}():\n    assert {i} == {i}\n\n\n" for i in range(4))
DIGEST = hashlib.sha256(TESTS.encode()).hexdigest()


def _box(daemon, project, **kwargs):
    box = developer_tools.WorkspaceToolbox(
        _Requester(daemon), str(project), can_edit=True, edit_suffixes={".py"}, **kwargs
    )
    box.can_move = box.can_rename = box.can_delete_folder = True
    return box


def _move_out_of_a_folder(daemon, project):
    """tests/old/test_all.py renamed to tests/test_all.py, then tests/old deleted."""
    (project / "tests" / "old").mkdir(parents=True)
    (project / "tests" / "old" / "test_all.py").write_text(TESTS)
    box = _box(daemon, project)
    renamed, text = box.call(
        _call(
            "workspace__rename",
            path="tests/old/test_all.py",
            to_path="tests/test_all.py",
        ),
        1,
    )
    folder, folder_text = box.call(
        _call("workspace__delete_folder", path="tests/old"), 2
    )
    box.close()
    return box, [renamed, folder], text, folder_text


def test_rename_and_delete_folder_are_offered_only_when_every_daemon_announces_them(
    project, daemon, monkeypatch
):
    box = developer_tools.WorkspaceToolbox(
        _Requester(daemon), str(project), can_edit=True
    )
    announced = {
        ("workspace.edit", "rename"),
        ("workspace.generate", "delete"),
        ("workspace.edit", "delete_folder"),
        ("workspace.generate", "delete_folder"),
    }
    monkeypatch.setattr(
        daemon_liveness, "announces", lambda s, f=None: (s, f) in announced
    )
    workspace_edits.offer_move(box)
    names = [s["function"]["name"] for s in box.schemas()]
    assert {"workspace__rename", "workspace__delete_folder"} <= set(names)
    assert "workspace__move" not in names  # Move's own abilities are not announced.
    assert box.tools["workspace__rename"]["read_only"] is False
    assert box.tools["workspace__delete_folder"]["read_only"] is False

    announced.discard(("workspace.generate", "delete_folder"))  # An older daemon.
    workspace_edits.offer_move(box)
    withheld = workspace_edits.offered(box)["withheld"]
    assert withheld["workspace__delete_folder"] == workspace_edits.not_announced(
        "delete_folder"
    )
    assert "workspace__rename" not in withheld
    plain = developer_tools.WorkspaceToolbox(_Requester(daemon), str(project))
    workspace_edits.offer_move(plain)
    assert workspace_edits.offered(plain)["withheld"]["workspace__rename"] == (
        workspace_edits.NOT_HERE
    )


def test_a_rename_and_a_folder_deletion_are_observations_with_the_daemon_s_hashes(
    project, daemon
):
    _toolbox, (renamed, folder), text, folder_text = _move_out_of_a_folder(
        daemon, project
    )

    assert renamed["tool"] == "rename" and renamed["is_error"] is False
    assert renamed["read_only"] is False
    assert renamed["moved_sha256"] == DIGEST
    assert renamed["source"]["sha256_before"] == DIGEST
    assert renamed["target"]["sha256_after"] == DIGEST
    assert text.startswith("Renamed tests/old/test_all.py to tests/test_all.py")
    assert folder["tool"] == "delete_folder" and folder["is_error"] is False
    assert folder["existed"] is True and folder["folders"] == ["tests/old"]
    assert "delivered when you finish" in folder_text
    # Back on disk as before the loop.
    assert (project / "tests" / "old" / "test_all.py").read_text() == TESTS
    assert not (project / "tests" / "test_all.py").exists()


def test_close_brings_back_the_rename_and_the_folder_as_delivery_entries(
    project, daemon
):
    box, _calls, _, _ = _move_out_of_a_folder(daemon, project)

    targets = workspace_edits.with_tool_edits([], box.edited_files)
    assert targets == [
        {"path": "tests/test_all.py", "content": TESTS, "source": "workspace_edit"}
    ]
    assert workspace_edits.deletions(box.edited_files) == [
        {"path": "tests/old/test_all.py", "delete": True, "sha256_expected": DIGEST}
    ]
    assert workspace_edits.folder_deletions(box.edited_files) == [
        {"path": "tests/old", "delete_folder": True}
    ]
    evidence = workspace_edits.observe_tools({}, {"tool_edits": box.edited_files})
    assert evidence["tool_edit_folder_deletions"] == ["tests/old"]


def test_refusals_reach_the_model_and_deliver_nothing(project, daemon):
    (project / "docs" / "old").mkdir(parents=True)
    (project / "src" / "old").mkdir()
    (project / "src" / "old" / "keep.py").write_text("x = 1\n")
    box = _box(daemon, project)

    held, text = box.call(_call("workspace__delete_folder", path="src/old"), 1)
    assert held["is_error"] is True and "src/old/keep.py" in text
    wrong, text = box.call(
        _call("workspace__rename", path="src/greet.py", to_path="src/greet.txt"), 2
    )
    assert wrong["is_error"] is True and "does not write .txt" in text
    taken, text = box.call(
        _call("workspace__rename", path="src/greet.py", to_path="src/big.py"), 3
    )
    assert taken["is_error"] is True and "already exists" in text
    box.docs_only = True  # A documentation task deletes documentation folders only.
    docs, text = box.call(_call("workspace__delete_folder", path="src/old"), 4)
    assert docs["is_error"] is True and (project / "src" / "old").is_dir()
    allowed, _ = box.call(_call("workspace__delete_folder", path="docs/old"), 5)
    assert allowed["is_error"] is False
    box.close()
    assert workspace_edits.with_tool_edits([], box.edited_files) == []
    assert workspace_edits.folder_deletions(box.edited_files) == [
        {"path": "docs/old", "delete_folder": True}
    ]


def test_a_deleted_folder_passes_and_a_refused_one_refutes():
    evidence = {
        "workspace_writes": [
            {"path": "old/a.py", "status": "deleted"},
            {"path": "old", "status": "deleted_folder", "folder": True},
        ]
    }
    outcome, _ = evaluate_workspace_writes(["old/a.py", "old"], evidence)
    assert outcome == "pass"
    evidence["workspace_writes"][1] = {
        "path": "old",
        "status": "rejected_delete_folder",
        "error": "the folder is not empty; it was left as it is",
    }
    outcome, observation = evaluate_workspace_writes(["old/a.py", "old"], evidence)
    assert outcome == "refuted" and "rejected_delete_folder" in observation


def test_a_read_is_stale_after_a_rename_or_its_folder_s_deletion():
    def read(path):
        return {"server": "workspace", "tool": "read", "arguments": {"path": path}}

    def change(tool, **arguments):
        return {"server": "workspace", "tool": tool, "arguments": arguments}

    results = [
        (0, 1, read("tests/a.py")),
        (1, 1, read("docs/old/b.md")),
        (2, 1, read("docs/older.md")),
        (3, 2, change("rename", path="tests/a.py", to_path="tests/c.py")),
        (4, 2, change("delete_folder", path="docs/old")),
    ]

    notes = tool_history._not_latest(results)

    assert notes[0] == " (the file changed after this read)"
    assert notes[1] == " (its folder was deleted after this read)"
    assert 2 not in notes  # docs/older.md is not under docs/old.


def test_the_prompt_points_to_rename_when_it_is_offered():
    rename = {"names": ["workspace__rename"]}
    both = {"names": ["workspace__move", "workspace__rename"]}

    assert workspace_edits.move_note(rename).startswith("\n\n## Renaming files")
    assert developer_tool_schemas.RENAME_NOTE in workspace_edits.move_note(both)
    assert workspace_edits.move_note(both).startswith(developer_tool_schemas.MOVE_NOTE)
    assert workspace_edits.move_note({"names": []}) == ""


def test_the_worker_delivers_the_rename_and_the_daemon_removes_the_folder_last(
    project, daemon, monkeypatch, sqlite_session, tmp_path
):
    bind = sqlite_session.get_bind()
    ProjectDiscovery.__table__.create(bind, checkfirst=True)
    worker_stages.use_engine(monkeypatch, bind)
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "audit"))
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", False)
    company = Company(company_name=f"Rename Co {tmp_path.name}")
    sqlite_session.add(company)
    sqlite_session.commit()
    sqlite_session.add(
        ProjectDiscovery(company_id=company.id, project_path=str(project))
    )
    sprint = Sprint(company_id=company.id, sprint_name="T", scope_size="S")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    item = BacklogItem(
        sprint_id=sprint.id, title="Move the old tests up", status="in_progress"
    )
    sqlite_session.add(item)
    sqlite_session.commit()
    box, calls, _, _ = _move_out_of_a_folder(daemon, project)
    agent = {
        "role": "Developer",
        "served_model": "m",
        "tool_calls": calls,
        "tool_edits": box.edited_files,
    }

    review = asyncio.run(
        worker_deliver._deliver_artifacts(
            _DaemonOverNATS(daemon),
            {"id": item.id, "title": item.title},
            agent,
            {"id": sprint.id, "company_id": company.id},
            "Moved the old tests up with the rename tool.",
        )
    )

    assert (project / "tests" / "test_all.py").read_text() == TESTS
    assert not (project / "tests" / "old").exists()
    assert "Deleted: tests/old/test_all.py, tests/old" in review
    sqlite_session.expire_all()
    run = sqlite_session.exec(
        select(AgentRun).where(AgentRun.external_ref == f"task-{item.id}")
    ).first()
    verification = sqlite_session.exec(
        select(Verification).where(Verification.agent_run_id == run.id)
    ).first()
    writes = {w["path"]: w["status"] for w in verification.evidence["workspace_writes"]}
    assert writes == {
        "tests/test_all.py": "written",
        "tests/old/test_all.py": "deleted",
        "tests/old": "deleted_folder",
    }
    assert verification.evidence["tool_edit_folder_deletions"] == ["tests/old"]
    checks = {c["name"]: c for c in verification.checks}
    assert checks["files_written"]["outcome"] == "pass"
    # The rename moved every test: none lost.
    assert checks["tests_removed"]["outcome"] == "pass"
    assert checks["tests_removed"]["removed"] == []
