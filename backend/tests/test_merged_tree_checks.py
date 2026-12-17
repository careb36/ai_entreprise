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

import pytest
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
)
from services.workspace import delivery_commands
from sprint_integration_helpers import _deliver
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
