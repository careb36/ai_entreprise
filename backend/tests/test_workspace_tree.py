"""The edit session's rename and folder deletion (``vscode-daemon/workspace_tree.py``).

Issue #832, design in ``docs/design/move-and-delete-files.md``. A rename moves
a whole file in one step: the same bytes read back at the new path before the
original goes, their sha256 computed by the daemon, never over an existing
file. A folder is deleted only once nothing is left in it but what the
session created; one that existed before is put back at finish, reported,
and removed by the delivery only while it is an empty real folder, which an
undo makes again. The daemon's functions run for real against ``tmp_path``.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import agent_tools_helpers
import delivery_snapshot  # the daemon's modules, on sys.path via conftest
import pytest
import workspace_edit
from agent_tools_helpers import SESSION, _edit, _sha
from console_producer_helpers import git
from workspace_read import ReadError

daemon = agent_tools_helpers.daemon
project = agent_tools_helpers.project

TESTS = "".join(f"def test_{i}():\n    assert {i} == {i}\n\n\n" for i in range(3))


def _finish(daemon, root):
    return workspace_edit.finish(str(root), SESSION, daemon._resolve_target_path)


def _rename(daemon, root, path, to_path):
    return _edit(daemon, root, op="rename", path=path, to_path=to_path)


def _delete_folder(daemon, root, path):
    return _edit(daemon, root, op="delete_folder", path=path)


@pytest.fixture()
def suite(project):
    (project / "tests").mkdir()
    (project / "tests" / "test_all.py").write_text(TESTS)
    return project


# --- rename -------------------------------------------------------------------


def test_a_rename_carries_the_same_bytes_with_their_hash(suite, daemon):
    digest = hashlib.sha256(TESTS.encode()).hexdigest()

    reply = _rename(daemon, suite, "tests/test_all.py", "tests/unit/test_all.py")

    target = suite / "tests" / "unit" / "test_all.py"
    assert target.read_text() == TESTS
    assert not (suite / "tests" / "test_all.py").exists()
    assert reply["op"] == "rename" and reply["moved_sha256"] == digest
    assert reply["source"] == {
        "path": "tests/test_all.py",
        "sha256_before": digest,
        "sha256_after": None,
        "deleted": True,
    }
    assert reply["target"] == {
        "path": "tests/unit/test_all.py",
        "sha256_before": None,
        "sha256_after": _sha(target),
        "lines": len(TESTS.splitlines()),
        "created": True,
    }
    assert reply["checked"] == "python" and reply["bytes"] == len(TESTS.encode())


def test_a_rename_never_replaces_a_file_or_reaches_outside(suite, daemon):
    (suite / "tests" / "test_other.py").write_text("x = 1\n")
    (suite / "docs").mkdir()
    (suite / "docs" / "half.md").write_text("a = (\n")
    os.symlink(suite / "tests", suite / "linked")
    for path, to_path, status in (
        ("tests/test_all.py", "tests/test_other.py", 409),
        ("tests/test_all.py", "../outside.py", 400),
        ("tests/test_all.py", ".git/hooks/pre_commit.py", 400),
        ("tests/test_all.py", ".env", 403),
        (".env", "src/leak.py", 403),
        ("linked/test_all.py", "tests/b.py", 400),  # A symlink along the way.
        ("tests/test_all.py", "tests/test_all.py", 400),
        ("tests/missing.py", "tests/b.py", 404),
        ("docs/half.md", "docs/half.py", 422),  # It would not parse as Python.
    ):
        with pytest.raises(ReadError) as refused:
            _rename(daemon, suite, path, to_path)
        assert refused.value.status == status, (path, to_path, refused.value.message)
    assert (suite / "tests" / "test_all.py").read_text() == TESTS
    assert (suite / "tests" / "test_other.py").read_text() == "x = 1\n"
    assert (suite / "docs" / "half.md").exists() and not (
        suite / "docs" / "half.py"
    ).exists()
    assert (
        not (suite.parent / "outside.py").exists()
        and not (suite / "src" / "leak.py").exists()
    )


def test_finish_reports_a_rename_as_a_deletion_and_a_creation(suite, daemon):
    original = (suite / "tests" / "test_all.py").read_bytes()
    _rename(daemon, suite, "tests/test_all.py", "tests/unit/test_all.py")

    files = {f["path"]: f for f in _finish(daemon, suite)["files"]}

    gone = files["tests/test_all.py"]
    assert gone["deleted"] is True and gone["content"] is None
    assert gone["sha256_original"] == hashlib.sha256(original).hexdigest()
    made = files["tests/unit/test_all.py"]
    assert made["created"] is True and made["content"] == TESTS
    # Back as before the session: the original, no new file or folder.
    assert (suite / "tests" / "test_all.py").read_bytes() == original
    assert not (suite / "tests" / "unit").exists()


def test_a_rename_back_and_forth_is_nothing_to_deliver(suite, daemon):
    _rename(daemon, suite, "tests/test_all.py", "tests/tmp.py")
    _rename(daemon, suite, "tests/tmp.py", "tests/test_all.py")

    files = {f["path"]: f for f in _finish(daemon, suite)["files"]}

    assert not any(f["changed"] or f.get("deleted") for f in files.values())
    assert (suite / "tests" / "test_all.py").read_text() == TESTS


# --- delete_folder --------------------------------------------------------------


def test_an_empty_folder_is_deleted_put_back_at_finish_and_reported(suite, daemon):
    (suite / "old" / "inner").mkdir(parents=True)

    reply = _delete_folder(daemon, suite, "old")

    assert reply["deleted"] is True and reply["existed"] is True
    assert reply["folders"] == ["old/inner", "old"] and reply["files"] == []
    assert not (suite / "old").exists()
    finished = _finish(daemon, suite)
    assert finished["folders"] == [
        {"path": "old", "folder": True, "deleted": True, "restored": True},
        {"path": "old/inner", "folder": True, "deleted": True, "restored": True},
    ]
    assert (suite / "old" / "inner").is_dir()  # Back as before the session.


def test_a_folder_holding_a_file_that_existed_is_refused_until_it_is_deleted(
    suite, daemon
):
    (suite / "old").mkdir()
    (suite / "old" / "__init__.py").write_text("")
    (suite / "old" / "keep.py").write_text("x = 1\n")

    with pytest.raises(ReadError) as held:
        _delete_folder(daemon, suite, "old")

    assert held.value.status == 409
    assert "old/__init__.py, old/keep.py" in held.value.message
    assert "workspace__delete" in held.value.message
    assert (suite / "old" / "keep.py").read_text() == "x = 1\n"
    (suite / "old" / "keep.py").write_text("")  # Emptied (by an edit, in a task).
    _edit(daemon, suite, op="delete", path="old/keep.py")
    _edit(daemon, suite, op="delete", path="old/__init__.py")
    assert _delete_folder(daemon, suite, "old")["deleted"] is True

    finished = _finish(daemon, suite)

    files = {f["path"]: f for f in finished["files"]}
    assert files["old/__init__.py"]["deleted"] is True
    assert [f["path"] for f in finished["folders"]] == ["old"]
    # The files written back into the folder put back first.
    assert (suite / "old" / "__init__.py").read_text() == ""
    assert (suite / "old" / "keep.py").exists()


def test_files_the_session_created_go_with_their_folder_and_their_hashes(suite, daemon):
    _edit(
        daemon,
        suite,
        op="move",
        path="tests/test_all.py",
        start_line=1,
        end_line=4,
        to_path="tests/split/deep/test_a.py",
    )
    created = suite / "tests" / "split" / "deep" / "test_a.py"
    digest = _sha(created)

    reply = _delete_folder(daemon, suite, "tests/split")

    assert reply["existed"] is False  # The session made it: nothing to deliver.
    assert reply["files"] == [
        {"path": "tests/split/deep/test_a.py", "sha256": digest, "lines": 4}
    ]
    assert reply["folders"] == ["tests/split/deep", "tests/split"]
    finished = _finish(daemon, suite)
    assert "folders" not in finished
    files = {f["path"]: f for f in finished["files"]}
    assert files["tests/split/deep/test_a.py"]["changed"] is False
    assert not files["tests/split/deep/test_a.py"].get("deleted")
    assert (suite / "tests" / "test_all.py").read_text() == TESTS
    assert not (suite / "tests" / "split").exists()


def test_a_folder_deletion_never_follows_a_symlink_or_takes_the_project(
    suite, daemon, tmp_path
):
    outside = tmp_path / "outside"
    outside.mkdir()
    (suite / "box").mkdir()
    os.symlink(outside, suite / "box" / "link")
    os.symlink(outside, suite / "alias")
    (suite / ".ssh").mkdir()
    for path, status in (
        ("box", 409),  # A symlink inside: named, never followed or removed.
        ("alias", 400),  # The folder itself reached through a symlink.
        (".", 400),
        (".git", 400),
        (".ssh", 403),
        ("missing", 404),
        ("tests/test_all.py", 404),
    ):
        with pytest.raises(ReadError) as refused:
            _delete_folder(daemon, suite, path)
        assert refused.value.status == status, (path, refused.value.message)
    assert (suite / "box" / "link").is_symlink() and outside.is_dir()
    assert (suite / ".git" / "config").exists()
    (suite / "cfg").mkdir()
    (suite / "cfg" / ".env").write_text("TOKEN=x\n")
    with pytest.raises(ReadError) as secret:
        _delete_folder(daemon, suite, "cfg")
    assert secret.value.status == 409 and ".env" not in secret.value.message
    assert "a file that may hold secrets" in secret.value.message


def test_a_file_changed_outside_the_session_holds_its_folder(suite, daemon):
    _edit(
        daemon,
        suite,
        op="move",
        path="tests/test_all.py",
        start_line=1,
        end_line=4,
        to_path="tests/split/test_a.py",
    )
    (suite / "tests" / "split" / "test_a.py").write_text("x = 'a person saved this'\n")

    with pytest.raises(ReadError) as held:
        _delete_folder(daemon, suite, "tests/split")

    assert (
        held.value.status == 409
        and "changed outside the edit tool" in held.value.message
    )
    assert (suite / "tests" / "split" / "test_a.py").exists()


# --- the delivery and its undo -------------------------------------------------------


def test_the_delivery_removes_an_emptied_folder_after_its_files(suite, daemon):
    (suite / "old").mkdir()
    (suite / "old" / "gone.py").write_text("")
    digest = _sha(suite / "old" / "gone.py")
    files = [  # The folder first: the daemon still takes it last.
        {"path": "old", "delete_folder": True},
        {"path": "old/gone.py", "delete": True, "sha256_expected": digest},
    ]

    reply = daemon.deliver_files(str(suite), files)

    assert reply["ok"] is True, reply
    statuses = {r["path"]: r["status"] for r in reply["files"]}
    assert statuses == {"old/gone.py": "deleted", "old": "deleted_folder"}
    assert not (suite / "old").exists()
    snapshot = {f["path"]: f for f in reply["snapshot"]["files"]}
    assert snapshot["old"]["folder"] is True and snapshot["old"]["after_sha256"] is None

    undone = delivery_snapshot.undo(
        str(suite), reply["snapshot"]["id"], daemon._resolve_target_path
    )

    assert {"path": "old", "folder": True} in undone["restored"]
    assert (suite / "old" / "gone.py").read_text() == ""


def test_the_delivery_leaves_a_folder_that_is_not_empty_or_a_symlink(suite, daemon):
    (suite / "full").mkdir()
    (suite / "full" / "keep.py").write_text("x = 1\n")
    (suite / "empty").mkdir()  # Removable, but only by its own name.
    os.symlink(suite / "empty", suite / "alias")

    writes = daemon.write_files(
        str(suite),
        [
            {"path": "full", "delete_folder": True},
            {"path": "alias", "delete_folder": True},
            {"path": "../", "delete_folder": True},
        ],
    )

    by_path = {w["path"]: w for w in writes}
    assert by_path["full"]["status"] == "rejected_delete_folder"
    assert "not empty" in by_path["full"]["error"]
    assert by_path["alias"]["status"] == "rejected_delete_folder"
    assert by_path["../"]["status"] == "rejected"
    assert (suite / "full" / "keep.py").exists() and (suite / "empty").is_dir()
    assert (suite / "alias").is_symlink()


def test_a_git_delivery_commits_the_rename_and_stages_nothing_for_the_folder(
    tmp_path, daemon
):
    root = tmp_path / "app"
    (root / "tests" / "old").mkdir(parents=True)
    (root / "tests" / "old" / "test_all.py").write_text(TESTS)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    spec = {"branch": "fabrique/task-9", "base": "", "message": "Task 9\n"}
    digest = hashlib.sha256(TESTS.encode()).hexdigest()
    files = [
        {"path": "tests/test_all.py", "content": TESTS},
        {"path": "tests/old/test_all.py", "delete": True, "sha256_expected": digest},
        {"path": "tests/old", "delete_folder": True},
    ]

    reply = daemon.deliver_files(str(root), files, spec)

    assert reply["ok"] is True, reply
    assert {r["path"]: r["status"] for r in reply["files"]}[
        "tests/old"
    ] == "deleted_folder"
    tree = git(root, "ls-tree", "-r", "--name-only", spec["branch"]).splitlines()
    assert tree == ["tests/test_all.py"]
    assert not (Path(reply["workspace_root"]) / "tests" / "old").exists()
    assert (
        root / "tests" / "old" / "test_all.py"
    ).read_text() == TESTS  # The checkout.


def test_an_undo_with_a_file_where_the_folder_was_changes_nothing(suite, daemon):
    (suite / "old").mkdir()
    reply = daemon.deliver_files(str(suite), [{"path": "old", "delete_folder": True}])
    assert reply["ok"] is True and not (suite / "old").exists()
    (suite / "old").write_text("a person's file\n")

    with pytest.raises(ReadError) as conflict:
        delivery_snapshot.undo(
            str(suite), reply["snapshot"]["id"], daemon._resolve_target_path
        )

    assert (
        conflict.value.status == 409 and "old (something else" in conflict.value.message
    )
    assert (suite / "old").read_text() == "a person's file\n"
