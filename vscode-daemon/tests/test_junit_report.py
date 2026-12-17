"""A JUnit report at a path the daemon names, read back by the daemon (``junit_report.py``, issue #781).

The backend asks for it on the sprint integration's suite, to compare the
failing tests with the base by id. The daemon chooses the path, reads the
file itself (never through a link, bounded) and removes it; the backend
decodes and hashes the bytes.
"""

from __future__ import annotations

import base64
import gzip
import os
import shlex
import subprocess
import sys

import junit_report
import shell_exec

ASK = {"format": "junit"}
PYTEST = f"{sys.executable} -m pytest -q -p no:cacheprovider"


def _project(root):
    (root / "test_a.py").write_text("def test_ok():\n    pass\n\ndef test_bad():\n    assert False\n")
    return root


def _xml(reply):
    return gzip.decompress(base64.b64decode(reply["test_report"]["content_gz_b64"])).decode()


def test_a_host_run_writes_the_report_where_the_daemon_said_and_it_is_read_back(tmp_path, monkeypatch):
    monkeypatch.delenv("FABRIQUE_SANDBOX_REQUIRED", raising=False)
    monkeypatch.delenv("FABRIQUE_EXEC_SHELL", raising=False)
    reply = shell_exec.execute_shell_command(PYTEST, str(_project(tmp_path)), test_report=ASK)
    assert reply["exit_code"] == 1
    report = reply["test_report"]
    assert report["state"] == "read" and report["bytes"] > 0
    assert 'name="test_bad"' in _xml(reply) and "<failure" in _xml(reply)
    assert "sha256" not in report  # The backend hashes what it received.
    assert not [p for p in os.listdir(tmp_path) if p.startswith(junit_report.PREFIX)]


def test_a_run_without_the_field_is_unchanged_and_one_that_writes_nothing_says_so(tmp_path):
    assert "test_report" not in shell_exec.execute_shell_command("echo hi", str(tmp_path))
    reply = shell_exec.execute_shell_command("echo hi", str(tmp_path), test_report=ASK)
    assert reply["exit_code"] == 0 and reply["test_report"]["state"] == "missing"


def test_the_path_is_added_to_pytest_s_own_options_quoted(tmp_path):
    spec = {"path": str(tmp_path / "r.xml"), "in_run": "/work space/it's.xml"}
    script = junit_report.wrap('printf "%s" "$PYTEST_ADDOPTS"', spec)
    env = {**os.environ, "PYTEST_ADDOPTS": "-p no:warnings"}
    out = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env=env).stdout
    assert shlex.split(out) == ["-p", "no:warnings", "--junitxml=/work space/it's.xml"]


def test_a_sandboxed_run_names_the_path_inside_the_mount(tmp_path):
    spec, note = junit_report.plan(ASK, str(tmp_path), {"mode": "container"})
    assert note is None and spec["in_run"].startswith("/workspace/" + junit_report.PREFIX)
    assert os.path.dirname(spec["path"]) == str(tmp_path)


def test_a_link_or_a_large_file_is_never_read_and_is_removed(tmp_path, monkeypatch):
    target = tmp_path / "secret.txt"
    target.write_text("not a report")
    spec = {"path": str(tmp_path / ".fabrique-junit-x.xml"), "in_run": ""}
    os.symlink(target, spec["path"])
    assert junit_report.collect(spec)["state"] == "not_regular"
    assert not os.path.lexists(spec["path"]) and target.read_text() == "not a report"
    with open(spec["path"], "wb") as handle:
        handle.write(os.urandom(4096))  # Does not compress.
    monkeypatch.setattr(junit_report, "MAX_SENT_BYTES", 1024)
    assert junit_report.collect(spec)["state"] == "too_large"
    assert not os.path.lexists(spec["path"])


def test_no_report_where_the_shell_is_not_posix_or_for_a_program(tmp_path, monkeypatch):
    monkeypatch.delenv("FABRIQUE_SANDBOX_REQUIRED", raising=False)
    monkeypatch.setenv("FABRIQUE_EXEC_SHELL", "/usr/bin/fish")
    spec, note = junit_report.plan(ASK, str(tmp_path), None)
    assert spec is None and note["state"] == "unsupported" and "fish" in note["reason"]
    spec, note = junit_report.plan(ASK, str(tmp_path), {"mode": "container", "purpose": "program"})
    assert spec is None and note["state"] == "unsupported"
    spec, note = junit_report.plan({"format": "tap"}, str(tmp_path), None)
    assert spec is None and note["state"] == "unsupported"


def test_the_command_policy_judges_the_command_as_sent(tmp_path, monkeypatch):
    monkeypatch.setenv("FABRIQUE_COMMAND_DENY", "export")
    reply = shell_exec.execute_shell_command("echo hi", str(tmp_path), test_report=ASK)
    if os.name != "nt":
        assert reply.get("exit_code") == 0, reply  # The daemon's own line is not refused.
