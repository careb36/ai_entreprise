"""The daemon's file writes keep a file's own style and its state private (issue #902).

- A CRLF file (Git for Windows, ``core.autocrlf=true``) is matched with ``\\n``
  endings and written back CRLF, by the edit tool and by a delivery; a byte
  order mark and the file's mode are kept (``line_endings``).
- The originals of edited files, the delivery journal, the snapshot store and
  the map cache are ``0600`` files in ``0700`` folders, tightened when they
  already exist, and a planted symlink is never followed (``atomic_write``).
- A rename that Windows refuses for a moment is tried again, bounded.

Ported from DeepSeek Harness (MIT, Copyright (c) 2026 DeepSeek).
"""

from __future__ import annotations

import errno
import json
import os
import stat
from pathlib import Path

import atomic_write
import daemon
import delivery_journal
import delivery_snapshot
import git_resolve
import line_endings
import pytest
import workspace_edit

SESSION = "ab" * 16
POSIX = pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.fixture
def state(tmp_path, monkeypatch):
    base = tmp_path / "state"
    monkeypatch.setenv("FABRIQUE_EDIT_STATE", str(base / "edits"))
    monkeypatch.setenv("FABRIQUE_DAEMON_STATE", str(base))
    monkeypatch.setenv("FABRIQUE_SNAPSHOT_STATE", str(base / "snapshots"))
    monkeypatch.setenv("FABRIQUE_MAP_STATE", str(base / "maps"))
    return base


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return root


def _edit(root: Path, **data):
    return workspace_edit.edit_file(str(root), {"session": SESSION, **data}, daemon._resolve_target_path)


# --- Line endings and byte order mark ------------------------------------


def test_the_edit_tool_matches_a_crlf_file_and_keeps_it_crlf(project, state):
    target = project / "app.py"
    target.write_bytes(b"a = 1\r\nb = 2\r\nc = 3\r\n")
    _edit(project, path="app.py", search="a = 1\nb = 2\n", replace="a = 10\nb = 20\n")
    assert target.read_bytes() == b"a = 10\r\nb = 20\r\nc = 3\r\n"
    reply = _edit(project, path="app.py", start_line=3, end_line=3, new_text="c = 30\nd = 4")
    assert target.read_bytes() == b"a = 10\r\nb = 20\r\nc = 30\r\nd = 4\r\n"
    assert reply["lines"] == 4 and "\r" not in reply["text"]
    # finish hands back the CRLF text, which a delivery then writes as it is.
    final = workspace_edit.finish(str(project), SESSION, daemon._resolve_target_path)["files"][0]
    assert final["content"] == "a = 10\r\nb = 20\r\nc = 30\r\nd = 4\r\n"


def test_an_lf_file_stays_lf_and_a_crlf_search_still_matches(project, state):
    target = project / "notes.txt"
    target.write_bytes(b"one\ntwo\nthree\n")
    _edit(project, path="notes.txt", search="one\r\ntwo\r\n", replace="1\r\n2\r\n")
    assert target.read_bytes() == b"1\n2\nthree\n"


def test_a_byte_order_mark_is_kept_and_does_not_fail_the_syntax_check(project, state):
    data = project / "data.json"
    data.write_bytes(line_endings.BOM.encode() + b'{\r\n  "a": 1\r\n}\r\n')
    _edit(project, path="data.json", search='"a": 1', replace='"a": 2')
    assert data.read_bytes() == b'\xef\xbb\xbf{\r\n  "a": 2\r\n}\r\n'
    code = project / "mod.py"
    code.write_bytes(b"\xef\xbb\xbfx = 1\ny = 2\n")
    reply = _edit(project, path="mod.py", start_line=1, end_line=1, new_text="x = 5")
    assert code.read_bytes() == b"\xef\xbb\xbfx = 5\ny = 2\n"
    assert reply["checked"] == "python" and "\ufeff" not in reply["text"]


@POSIX
def test_the_edit_tool_keeps_the_file_s_mode(project, state):
    script = project / "run.py"
    script.write_bytes(b"print(1)\n")
    script.chmod(0o755)
    _edit(project, path="run.py", search="print(1)", replace="print(2)")
    assert _mode(script) == 0o755 and script.read_bytes() == b"print(2)\n"


def test_a_delivered_edit_of_a_crlf_file_changes_only_its_lines(project, state):
    target = project / "app.py"
    target.write_bytes(b"a = 1\r\nb = 2\r\nc = 3\r\n")
    [report] = daemon.write_files(str(project), [
        {"path": "app.py", "edits": [{"search": "b = 2\nc = 3\n", "replace": "b = 20\nc = 3\n"}]},
    ])
    assert report["status"] == "written", report
    assert target.read_bytes() == b"a = 1\r\nb = 20\r\nc = 3\r\n"
    assert (report["additions"], report["deletions"]) == (1, 1)


def test_whole_content_keeps_the_replaced_file_s_style_unless_it_chose_its_own(project, state):
    crlf, bom, chose, new = (project / n for n in ("crlf.txt", "bom.json", "chose.txt", "new.txt"))
    crlf.write_bytes(b"x\r\ny\r\n")
    bom.write_bytes(b'\xef\xbb\xbf{"a": 1}\n')
    chose.write_bytes(b"x\r\n")
    reports = daemon.write_files(str(project), [
        {"path": "crlf.txt", "content": "x\nz\n"},
        {"path": "bom.json", "content": '{"a": 2}\n'},
        {"path": "chose.txt", "content": "x\ny\r\n"},
        {"path": "new.txt", "content": "n\n"},
    ])
    assert [r["status"] for r in reports] == ["written"] * 4
    assert crlf.read_bytes() == b"x\r\nz\r\n"
    assert bom.read_bytes() == b'\xef\xbb\xbf{"a": 2}\n'
    assert chose.read_bytes() == b"x\ny\r\n"  # It has a \r: as given.
    assert new.read_bytes() == b"n\n"


@POSIX
def test_a_delivery_keeps_the_mode_and_a_new_file_gets_the_default_one(project, state):
    script = project / "tool.sh"
    script.write_bytes(b"echo 1\n")
    script.chmod(0o750)
    daemon.write_files(str(project), [{"path": "tool.sh", "content": "echo 2\n"},
                                      {"path": "fresh.txt", "content": "new\n"}])
    umask = os.umask(0)
    os.umask(umask)
    assert _mode(script) == 0o750
    assert _mode(project / "fresh.txt") == 0o666 & ~umask
    assert not [p for p in project.iterdir() if p.name.endswith(".tmp")]


def test_the_majority_rule_is_shared_with_the_conflict_resolver():
    for text in ("a\r\nb\r\nc\n", "a\nb\nc\r\n", "", "a\r\nb\n"):
        assert git_resolve.newline_of(text) == line_endings.newline_of(text)
    assert line_endings.newline_of("a\r\nb\r\nc\n") == "\r\n"
    assert line_endings.newline_of("a\r\nb\n") == "\n"  # A tie is LF.


# --- Private state -------------------------------------------------------


@POSIX
def test_the_edit_state_is_private_and_an_open_folder_is_tightened(project, state):
    (state / "edits").mkdir(parents=True, mode=0o755)
    (state / "edits").chmod(0o755)
    (project / "a.txt").write_bytes(b"secret-ish\n")
    _edit(project, path="a.txt", search="secret-ish", replace="changed")
    session = state / "edits" / SESSION
    assert _mode(state / "edits") == 0o700 and _mode(session) == 0o700
    assert _mode(session / "0.orig") == 0o600 and _mode(session / "manifest.json") == 0o600
    assert (session / "0.orig").read_bytes() == b"secret-ish\n"


@POSIX
def test_the_journal_and_the_snapshot_store_are_private(project, state):
    delivery_journal.once("job-1", lambda: {"ok": True, "files": []})
    [entry] = (state / "deliveries").iterdir()
    assert _mode(state) == 0o700 and _mode(state / "deliveries") == 0o700 and _mode(entry) == 0o600
    assert json.loads(entry.read_text()) == {"ok": True, "files": []}
    (project / "a.txt").write_bytes(b"before\n")
    reply = delivery_snapshot.deliver(str(project), [{"path": "a.txt", "content": "after\n"}],
                                      daemon.write_files, daemon._resolve_target_path)
    assert reply["ok"] and "snapshot" in reply, reply
    store = delivery_snapshot.store_for(project.resolve())
    assert _mode(state / "snapshots") == 0o700 and _mode(store) == 0o700


@POSIX
def test_a_planted_symlink_is_never_followed(tmp_path, monkeypatch):
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"theirs\n")
    folder = tmp_path / "private"
    # At the final path: the link itself is replaced, its target untouched.
    folder.mkdir(mode=0o700)
    (folder / "entry.json").symlink_to(outside)
    atomic_write.write_private(folder / "entry.json", b"ours\n")
    assert outside.read_bytes() == b"theirs\n"
    assert not (folder / "entry.json").is_symlink() and _mode(folder / "entry.json") == 0o600
    # At the temporary path: the exclusive create refuses it.
    monkeypatch.setattr(atomic_write.secrets, "token_hex", lambda n: "fixed")
    (folder / ".other.json.fixed.tmp").symlink_to(outside)
    with pytest.raises(FileExistsError):
        atomic_write.write_private(folder / "other.json", b"ours\n")
    assert outside.read_bytes() == b"theirs\n" and not (folder / "other.json").exists()


# --- Windows rename retry ------------------------------------------------


def _flaky_replace(monkeypatch, failures):
    real, calls, sleeps = os.replace, [], []

    def replace(source, target):
        calls.append(target)
        if failures:
            raise OSError(failures.pop(0), "busy")
        real(source, target)

    monkeypatch.setattr(atomic_write.os, "replace", replace)
    monkeypatch.setattr(atomic_write.time, "sleep", sleeps.append)
    return calls, sleeps


def test_a_transient_windows_rename_failure_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic_write, "_windows", lambda: True)
    target = tmp_path / "f.txt"
    target.write_bytes(b"old")
    calls, sleeps = _flaky_replace(monkeypatch, [errno.EBUSY, errno.EACCES, errno.EPERM])
    atomic_write.replace(target, b"new")
    assert target.read_bytes() == b"new" and len(calls) == 4
    assert sleeps == pytest.approx([0.02, 0.04, 0.08])


def test_the_retry_is_bounded_and_windows_only(tmp_path, monkeypatch):
    target = tmp_path / "f.txt"
    target.write_bytes(b"old")
    monkeypatch.setattr(atomic_write, "_windows", lambda: True)
    calls, sleeps = _flaky_replace(monkeypatch, [errno.EBUSY] * 20)
    with pytest.raises(OSError):
        atomic_write.replace(target, b"new")
    assert len(calls) == atomic_write.RENAME_RETRY_LIMIT + 1 and max(sleeps) == 0.2
    assert target.read_bytes() == b"old" and [p.name for p in tmp_path.iterdir()] == ["f.txt"]
    monkeypatch.setattr(atomic_write, "_windows", lambda: False)
    calls, _ = _flaky_replace(monkeypatch, [errno.EBUSY])
    with pytest.raises(OSError):
        atomic_write.replace(target, b"new")
    assert len(calls) == 1
    monkeypatch.setattr(atomic_write, "_windows", lambda: True)
    calls, _ = _flaky_replace(monkeypatch, [errno.ENOSPC])
    with pytest.raises(OSError):
        atomic_write.replace(target, b"new")
    assert len(calls) == 1
