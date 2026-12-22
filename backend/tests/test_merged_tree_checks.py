"""The merged tree's type check and lint as their own observations, and its ancestry (issue #781).

Point 4: a clean merge, or a verified resolution, can still not type check
(two tasks that never touched the same lines). The integration now runs the
folders' ``lint`` and ``typecheck`` at the integrated commit, judged on the
files the daemon saw the sprint change against its base
(``vscode-daemon/sprint_integration.changed_files``), and a failure is
``checks_failed``, waiting for a person (``release/integration_checks.py``).
Point 7: each integration reports whether the sprint's committed resolutions
are still in the branch's history or were reverted
(``sprint_integration.ancestry``). Real git and real commands in ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import sys

import pytest
import shell_exec
import sprint_integration  # the daemon's modules, on sys.path via conftest
from config import settings
from models.integration import PUBLISHABLE, WAITS_FOR_A_PERSON
from services.loop import delivery_checks, delivery_static
from services.release import (
    integration,
    integration_baseline,
    integration_checks,
    integration_review,
    integration_state,
    suite_baseline,
    suite_report,
)
from services.workspace import delivery_commands, project_profile
from sprint_integration_helpers import _deliver
from test_app_check import _Daemon
from test_git_workflow import git, repo  # noqa: F401 - repo is a fixture
from test_stack_roots import _clean_env, _ctx  # noqa: F401 - an autouse fixture
from test_static_checks import TS6133, _printed_in, _prints, _web  # noqa: F401

SPRINT = "fabrique/sprint-4"
CHANGED = ["web/src/pages/TaskDetails.wideScreens.test.tsx", "web/src/new.ts"]


def _merged_tree(tmp_path, overrides, changed=CHANGED, outputs=None):
    """The static checks as the integration runs them: no delivery's writes,
    the sprint's changed files given."""
    ctx, _daemon, evidence = _ctx(tmp_path, overrides)
    asyncio.run(delivery_static.run(ctx, list(changed), outputs))
    return evidence


# --- point 4: the checks and the status --------------------------------------------


def test_a_type_error_in_a_file_the_sprint_changed_holds_the_merge(tmp_path):
    overrides = _web(tmp_path, lint=_prints("ok", 0), typecheck=_prints(TS6133, 2))
    evidence = _merged_tree(tmp_path, overrides)
    test_run = {"command": "npm test", "exit_code": 0, **evidence}

    assert integration.status_of(None, test_run) == "checks_failed"
    checks = {c["check"]: c for c in integration_checks.summary(test_run)}
    assert checks["tests"]["outcome"] == "pass"
    assert checks["lint"]["outcome"] == "pass"
    assert checks["typecheck"]["outcome"] == "refuted"
    assert checks["typecheck"]["folder"] == "web"
    assert "TS6133" in checks["typecheck"]["observation"]
    assert len(checks["typecheck"]["output_sha256"]) == 64
    # A failing suite says more than the type check: tests_failed first.
    assert integration.status_of(None, {**test_run, "exit_code": 1}) == "tests_failed"


def test_errors_only_in_files_the_sprint_did_not_change_pass_with_a_note(tmp_path):
    old = "src/old.ts(1,1): error TS2304: Cannot find name 'x'."
    evidence = _merged_tree(tmp_path, _web(tmp_path, typecheck=_prints(old, 2)))
    test_run = {"command": "npm test", "exit_code": 0, **evidence}
    assert integration.status_of(None, test_run) == "tests_passed"
    (typecheck,) = [
        c for c in integration_checks.summary(test_run) if c["check"] == "typecheck"
    ]
    assert (
        typecheck["outcome"] == "pass" and "did not change" in typecheck["observation"]
    )


def test_nothing_changed_in_a_folder_runs_nothing_there(tmp_path):
    evidence = _merged_tree(
        tmp_path, _web(tmp_path, typecheck=_prints(TS6133, 2)), changed=["README.md"]
    )
    assert (
        integration_checks.summary({"command_runs": evidence.get("command_runs")}) == []
    )


def test_checks_failed_waits_for_a_person_and_is_not_approved_or_counted_integrated():
    assert "checks_failed" in WAITS_FOR_A_PERSON
    assert "checks_failed" in PUBLISHABLE
    assert "checks_failed" in integration_review.NOT_APPROVABLE
    assert integration_state.state_of("checks_failed") == "failed"


@pytest.mark.parametrize("changed", [["web/a.ts"], None])
def test_the_suite_run_passes_the_sprint_s_files_or_says_why_not(changed, monkeypatch):
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", True)
    seen = {}

    async def fake(
        nats,
        sprint,
        evidence,
        engine,
        application=True,
        static_files=None,
        static_outputs=None,
    ):
        seen["static_files"] = static_files
        evidence["test_run"] = {"command": "npm test", "exit_code": 0}

    monkeypatch.setattr(delivery_checks, "run_delivery_tests", fake)
    reply = {"test_worktree": "/w", "commit": "c" * 40}
    if changed is not None:
        reply["changed_files"] = changed
    test_run = asyncio.run(
        integration._run_suite(None, None, {"sprint_id": 1, "company_id": 1}, reply)
    )
    assert seen["static_files"] == changed
    if changed is None:
        assert test_run["static_reason"] == integration_checks.NO_CHANGED_FILES
    else:
        assert "static_reason" not in test_run


# --- the daemon: what changed, and the resolutions' ancestry ------------------------


def _integrate(root, merge, ancestry=()):
    return sprint_integration.integrate(
        str(root),
        {"branch": SPRINT, "base": "", "merge": merge, "ancestry": list(ancestry)},
    )


def test_the_daemon_lists_what_the_sprint_changed_against_its_base(repo):  # noqa: F811
    _deliver(repo, 1, {"web/src/a.ts": "a\n"})
    _deliver(repo, 2, {"api/b.py": "b = 1\n"})
    reply = _integrate(repo, ["fabrique/task-1", "fabrique/task-2"])
    assert sorted(reply["changed_files"]) == ["api/b.py", "web/src/a.ts"]
    assert reply["changed_files_truncated"] is False
    assert reply["ancestry"] == []


def test_the_daemon_tells_whether_each_resolution_stayed_in_the_history(repo):  # noqa: F811
    _deliver(repo, 1, {"a.py": "a = 1\n"})
    _deliver(repo, 2, {"b.py": "b = 1\n"})
    _deliver(repo, 3, {"c.py": "c = 1\n"})
    first = _integrate(repo, ["fabrique/task-1", "fabrique/task-2"])
    one, two = (m["commit"] for m in first["merged"])
    elsewhere = git(repo, "rev-parse", "fabrique/task-3").strip()
    worktree = first["worktree"]
    git(
        worktree,
        "-c",
        "user.name=P",
        "-c",
        "user.email=p@example.invalid",
        "revert",
        "--no-edit",
        "-m",
        "1",
        two,
    )

    reply = _integrate(
        repo,
        ["fabrique/task-1", "fabrique/task-2"],
        [one, two, elsewhere, "0" * 40, "not-a-commit"],
    )

    states = {e["commit"]: e for e in reply["ancestry"]}
    assert set(states) == {one, two, elsewhere, "0" * 40}
    assert states[one]["state"] == "in_history"
    assert states[two]["state"] == "reverted"
    assert states[two]["reverted_by"] == git(worktree, "rev-parse", "HEAD").strip()
    assert states[elsewhere]["state"] == "not_in_history"
    assert states["0" * 40]["state"] == "absent"


# --- point 4: the same checks at the base ----------------------------------------

OLD = "src/old.ts(1,1): error TS2304: Cannot find name 'x'."
MOVED = "src/old.ts(9,3): error TS2304: Cannot find name 'x'."
RENAMED = "src/uses.ts(4,7): error TS2339: Property 'total' does not exist."


def test_an_error_reads_the_same_wherever_its_line_moved():
    keys = integration_baseline.error_keys
    assert keys(OLD)[0][0] == keys(MOVED)[0][0]
    ruff = keys("/w/api/a.py:10:5: F401 `os` imported but unused", "/w")
    assert ruff == [
        (
            "api/a.py: F401 `os` imported but unused",
            "api/a.py:10:5: F401 `os` imported but unused",
        )
    ]
    stylish = "/w/src/a.ts\n  10:5  error  'x' is unused  no-unused-vars\n"
    ((key, _line),) = keys(stylish, "/w")
    assert key == "src/a.ts error 'x' is unused no-unused-vars"
    assert keys("Found 2 errors.") == []


def test_only_an_error_the_base_did_not_have_is_new():
    new = integration_baseline.new_errors
    assert new(f"{MOVED}\n{RENAMED}", OLD, ["src/new.ts"]) == [RENAMED]
    # Twice now, once at the base: one is new.
    assert new(f"{OLD}\n{MOVED}", OLD, []) == [MOVED]
    # An error in a file the sprint changed is judged there, not here.
    assert new(RENAMED, "", ["src/uses.ts"]) == []


def _record(output_code=2):
    return {
        "kind": "static",
        "check": "typecheck",
        "folder": "web",
        "command": "npm run typecheck",
        "exit_code": output_code,
        "judged_files": ["src/new.ts"],
        "errors_in": [],
        "names_files": True,
        "output_tail": OLD,
    }


def test_the_base_run_decides_new_unverifiable_or_none_new():
    judge = integration_baseline.judge
    base = {"command": "npm run typecheck", "exit_code": 2, "output_sha256": "s"}
    roots = (None, None)
    same = judge(_record(), base, MOVED, OLD, roots, "b" * 40)
    assert same["outcome"] == "no_new_errors" and same["commit"] == "b" * 40
    clean = judge(_record(), {**base, "exit_code": 0}, RENAMED, "", roots, "b" * 40)
    assert clean["outcome"] == "new_errors" and clean["new_errors"] == [RENAMED]
    missing = judge(_record(), {**base, "exit_code": 127}, RENAMED, "", roots, None)
    assert missing["outcome"] == "unverifiable"
    silent = judge(_record(), base, RENAMED, "cannot read tsconfig", roots, None)
    assert silent["outcome"] == "unverifiable"
    none = judge(
        _record(),
        {**base, "exit_code": None, "reason": "no sandbox"},
        "",
        "",
        roots,
        None,
    )
    assert none["outcome"] == "unverifiable" and none["reason"] == "no sandbox"


def test_a_new_error_in_a_file_the_sprint_did_not_change_holds_the_merge(
    tmp_path, monkeypatch
):
    outputs = {}
    overrides = _web(tmp_path, typecheck=_prints(f"{OLD}\n{RENAMED}", 2))
    evidence = _merged_tree(tmp_path, overrides, outputs=outputs)
    assert ("web", "typecheck") in outputs
    ran = []

    async def nothing(_ctx):
        return None

    async def box(_ctx):
        return {"mode": "host"}, None

    async def run_in_folder(ctx, kind, folder, command, _box, _why):
        ran.append((ctx.evidence["workspace_root"], kind, folder, command))
        return {"command": command, "exit_code": 2, "output_sha256": "s"}, OLD

    for name, fake in (
        ("prepare_stack_image", nothing),
        ("install_dependencies", nothing),
        ("sandbox_box", box),
        ("run_in_folder", run_in_folder),
    ):
        monkeypatch.setattr(delivery_commands, name, fake)
    reply = {"base_worktree": "/base", "base_commit": "b" * 40, "test_worktree": "/w"}
    runs = evidence["command_runs"]
    asyncio.run(integration_baseline.run(None, None, {"id": 1}, reply, runs, outputs))
    (record,) = [r for r in runs if r["kind"] == "static"]
    assert ran == [("/base", "static", "web", record["command"])]
    assert record["baseline"]["outcome"] == "new_errors"
    test_run = {"command": "npm test", "exit_code": 0, "command_runs": runs}
    assert integration.status_of(None, test_run) == "checks_failed"
    (typecheck,) = integration_checks.summary(test_run)[1:]
    assert typecheck["outcome"] == "refuted"
    assert "TS2339" in typecheck["observation"]
    assert typecheck["baseline"]["commit"] == "b" * 40

    # Without a worktree at the base (an older daemon) they are only noted.
    del record["baseline"]
    asyncio.run(integration_baseline.run(None, None, {"id": 1}, {}, runs, outputs))
    assert record["baseline"]["outcome"] == "unverifiable"
    assert integration.status_of(None, test_run) == "tests_passed"


def test_the_daemon_makes_a_worktree_at_the_base_when_asked(repo):  # noqa: F811
    base = git(repo, "rev-parse", "HEAD").strip()
    _deliver(repo, 1, {"web/src/a.ts": "a\n"})
    spec = {"branch": SPRINT, "base": "", "merge": ["fabrique/task-1"]}
    assert "base_worktree" not in sprint_integration.integrate(str(repo), spec)
    reply = sprint_integration.integrate(
        str(repo), {**spec, "baseline": True, "attempt": "abc"}
    )
    assert reply["base_commit"] == base
    assert git(reply["base_worktree"], "rev-parse", "HEAD").strip() == base
    assert reply["base_worktree"] != reply["test_worktree"]


# --- the suite against the base, by failing test id (JUnit report) ------------------

PY_TEST = f"{sys.executable} -m pytest -q -p no:cacheprovider"
OLD_TESTS = "def test_old():\n    assert False\n\ndef test_keep():\n    assert True\n"


class _Reporting(_Daemon):
    """The real handlers, the request's ``test_report`` passed through."""

    async def request(self, subject, payload, timeout=5.0):
        if subject != "workspace.execute" or "test_report" not in payload:
            return await super().request(subject, payload, timeout)
        self.requests.append((subject, payload))
        return shell_exec.execute_shell_command(
            payload["command"],
            payload["workspace_root"],
            payload.get("sandbox"),
            None,
            payload.get("timeout_seconds"),
            test_report=payload["test_report"],
        )


def _project(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _suite_at_both(tmp_path, head_files, changed, base_tests=OLD_TESTS):
    """The integration's suite at a head folder, then at the base folder."""
    old = {"tests/test_old.py": base_tests}
    base = _project(tmp_path / "base", old)
    head = _project(tmp_path / "head", {**old, **head_files})
    daemon = _Reporting()
    evidence = {"workspace_root": str(head), "test_report": suite_baseline.REPORT}
    ctx = project_profile.Context(daemon, {"id": None}, evidence, None)
    asyncio.run(delivery_commands.run_tests(ctx, PY_TEST))
    test_run = evidence["test_run"]
    reply = {
        "base_worktree": str(base),
        "base_commit": "b" * 40,
        "changed_files": changed,
    }
    asyncio.run(
        suite_baseline.run(
            daemon, None, {"id": None}, reply, test_run, evidence["test_report_reply"]
        )
    )
    assert not list(head.glob(".fabrique-junit-*")) and not list(
        base.glob(".fabrique-junit-*")
    )
    return test_run, daemon


def test_a_test_that_already_failed_at_the_base_no_longer_holds_the_merge(tmp_path):
    test_run, daemon = _suite_at_both(
        tmp_path, {"src/app.py": "x = 1\n"}, ["src/app.py"]
    )
    assert test_run["exit_code"] == 1
    assert test_run["report"]["state"] == "read" and test_run["report"]["failed"] == 1
    assert len(test_run["report"]["sha256"]) == 64
    baseline = test_run["baseline"]
    assert baseline["outcome"] == "only_base_failures", baseline
    assert baseline["already_failing"] == ["tests.test_old::test_old"]
    assert [
        p["workspace_root"] for s, p in daemon.requests if s == "workspace.execute"
    ] == [
        str(tmp_path / "head"),
        str(tmp_path / "base"),
    ]
    assert integration.status_of(None, test_run) == "tests_passed"
    (tests,) = integration_checks.summary(test_run)
    assert (
        tests["outcome"] == "pass"
        and "already failed at the base" in tests["observation"]
    )


def test_a_new_failure_behind_an_old_one_is_still_the_sprint_s(tmp_path):
    new = {"tests/test_new.py": "def test_new():\n    assert False\n"}
    test_run, _daemon = _suite_at_both(tmp_path, new, ["tests/test_new.py"])
    baseline = test_run["baseline"]
    assert baseline["outcome"] == "new_failures"
    assert baseline["new"] == ["tests.test_new::test_new"]
    assert baseline["already_failing"] == ["tests.test_old::test_old"]
    assert integration.status_of(None, test_run) == "tests_failed"
    (tests,) = integration_checks.summary(test_run)
    assert tests["outcome"] == "refuted" and "did not exist" in tests["observation"]


def test_the_sprint_s_own_test_file_and_a_lost_pass_are_never_excused():
    head = {
        "state": "read",
        "sha256": "h",
        "bytes": 1,
        "files": {},
        "outcomes": {"tests.test_old::test_old": "fail", "pkg.test_b::test_b": "fail"},
    }
    base = {
        "state": "read",
        "sha256": "b",
        "bytes": 1,
        "files": {},
        "outcomes": {
            "tests.test_old::test_old": "fail",
            "pkg.test_b::test_b": "fail",
            "tests.test_old::test_keep": "pass",
        },
    }
    run = {"command": PY_TEST, "exit_code": 1}
    found = suite_baseline.judge(head, base, run, ["backend/pkg/test_b.py"], "b" * 40)
    assert found["outcome"] == "new_failures"
    assert found["own"] == ["pkg.test_b::test_b"]
    assert found["not_passing"] == [
        "tests.test_old::test_keep"
    ]  # PASS_TO_PASS, not run
    assert found["already_failing"] == ["tests.test_old::test_old"]
    # At the base the exit status contradicts the report: nothing is compared.
    found = suite_baseline.judge(head, base, {**run, "exit_code": 0}, [], None)
    assert found["outcome"] == "unverifiable"
    missing = {"state": "missing", "reason": "no report"}
    assert (
        suite_baseline.judge(head, missing, run, [], None)["outcome"] == "unverifiable"
    )
    assert (
        suite_baseline.judge(head, base, {**run, "exit_code": 2}, [], None)["outcome"]
        == "unverifiable"
    )


@pytest.mark.parametrize(
    ("command", "one_run"),
    [
        ("pytest -q", True),
        ("cd backend && python3 -m pytest tests -x", True),
        ("PYTHONPATH=.:app poetry run pytest -q", True),
        ("uv run py.test", True),
        ("pytest && npm test", False),
        ("pytest; pytest other", False),
        ("make test", False),
        ("npm test", False),
        ("pytest $(cat args)", False),
    ],
)
def test_only_one_pytest_run_is_compared_by_its_report(command, one_run):
    assert (suite_baseline.single_pytest(command) is None) is one_run


def test_without_a_usable_report_the_exit_status_decides_as_before(monkeypatch):
    async def never(*_args):
        raise AssertionError("no run at the base")

    monkeypatch.setattr(delivery_commands, "run_tests", never)
    reply = {"base_worktree": "/b", "changed_files": []}
    for command, field in [
        ("npm test", None),
        (PY_TEST, None),
        (
            PY_TEST,
            {
                "state": "unsupported",
                "reason": "the host runs commands through cmd.exe",
            },
        ),
        (PY_TEST, {"state": "read", "content_gz_b64": "not base64!"}),
    ]:
        test_run = {"command": command, "exit_code": 1}
        asyncio.run(suite_baseline.run(None, None, {"id": 1}, reply, test_run, field))
        assert test_run["baseline"]["outcome"] == "unverifiable"
        assert integration.status_of(None, test_run) == "tests_failed"
    passed = {"command": PY_TEST, "exit_code": 0}
    asyncio.run(suite_baseline.run(None, None, {"id": 1}, reply, passed, None))
    assert passed["report"]["state"] == "missing"
    # Not compared, and it says so; the exit status decides, as before.
    assert passed["baseline"]["outcome"] == "unverifiable"
    assert integration.status_of(None, passed) == "tests_passed"
    (tests,) = integration_checks.summary(passed)
    assert "not compared with the base" in tests["observation"]


def test_a_passing_suite_names_the_tests_it_no_longer_runs(tmp_path):
    base = "def test_a(): pass\ndef test_b(): pass\ndef test_c(): pass\n"
    base += "def test_moved(): pass\n"
    files = {
        "tests/test_old.py": "import pytest\n\n\ndef test_a(): pass\n"
        "@pytest.mark.skip\ndef test_b(): pass\n",
        "tests/test_new.py": "def test_moved(): pass\n",
    }
    test_run, _daemon = _suite_at_both(tmp_path, files, list(files), base)
    assert test_run["exit_code"] == 0
    assert test_run["counts"] == {"passed": 2, "failed": 0, "skipped": 1}
    baseline = test_run["baseline"]
    assert baseline["outcome"] == "tests_lost", baseline
    assert baseline["skipped_here"] == ["tests.test_old::test_b"]
    assert baseline["missing_here"] == ["tests.test_old::test_c"]
    # Said on the integration; its status stays the suite's.
    assert integration.status_of(None, test_run) == "tests_passed"
    (tests,) = integration_checks.summary(test_run)
    assert tests["outcome"] == "pass"
    assert "are skipped here: tests.test_old::test_b" in tests["observation"]
    assert (
        "did not run here (removed or renamed): tests.test_old::test_c"
        in (tests["observation"])
    )


def test_a_passing_suite_that_lost_nothing_says_so(tmp_path):
    kept = "def test_a(): pass\n"
    test_run, _daemon = _suite_at_both(tmp_path, {"tests/test_n.py": kept}, [], kept)
    assert test_run["baseline"]["outcome"] == "none_lost"
    assert "passed here too" in suite_baseline.sentence(test_run)


def test_a_suite_that_passed_no_test_leaves_the_integration_untested(tmp_path):
    files = {
        "tests/test_old.py": "import pytest\npytestmark = pytest.mark.skip\n"
        "def test_a(): pass\n"
    }
    test_run, _daemon = _suite_at_both(tmp_path, files, [], "def test_a(): pass\n")
    assert test_run["exit_code"] == 0
    assert integration.status_of(None, test_run) == "untested"
    (tests,) = integration_checks.summary(test_run)
    assert tests["outcome"] == "unverifiable"


def _packed(xml: str) -> dict:
    data = gzip.compress(xml.encode())
    return {"state": "read", "content_gz_b64": base64.b64encode(data).decode()}


def test_the_report_is_read_with_no_entity_expanded_and_within_its_bound(monkeypatch):
    xml = (
        '<testsuites><testsuite><testcase classname="t.test_a" name="test_x">'
        '<skipped/></testcase><testcase classname="t.test_a" name="test_x"><error/>'
        '</testcase><testcase classname="" name="t.test_broken"><error/></testcase>'
        '<testcase classname="t.test_a" name="test_y" file="t/test_a.py"/></testsuite></testsuites>'
    )
    report = suite_report.read(_packed(xml))
    assert report["outcomes"] == {
        "t.test_a::test_x": "fail",  # written twice: the worse outcome
        "t.test_broken": "fail",  # a collection error
        "t.test_a::test_y": "pass",
    }
    assert report["files"] == {"t.test_a::test_y": "t/test_a.py"}
    bomb = '<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa">]><testsuite>&a;</testsuite>'
    assert suite_report.read(_packed(bomb))["state"] == "unreadable"
    assert suite_report.read(_packed("<testsuite>"))["state"] == "unreadable"
    assert (
        suite_report.read(_packed("<testsuite/>"))["reason"]
        == "the report names no test case"
    )
    monkeypatch.setattr(suite_report, "MAX_REPORT_BYTES", 100)
    assert "inflates" in suite_report.read(_packed(xml))["reason"]
