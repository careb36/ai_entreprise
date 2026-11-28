"""The platform's safe autofix of a delivery, committed apart (issue #782).

The project's own fixer (ESLint when its lint script runs it, Ruff when it is
configured) runs on the files the delivery wrote; what changed is the
daemon's sha256 before and after, and is committed on the task's branch as
the platform's commit (``loop/delivery_autofix``,
``workspace/delivery_commands.commit_paths``, ``evidence/required_checks``).
The daemon here is a stub; ``test_git_commit_autofix`` runs the real commit.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from services.evidence import required_checks
from services.loop import delivery_autofix
from services.workspace import daemon_liveness, delivery_commands, project_profile
from test_app_check import _write

NODE = {
    "stack": "node",
    "lint": "npm run lint --if-present",
    "lint_script": "eslint src",
    "declared": ["lint"],
    "source": {"lint": "detected"},
}


class _Stub:
    """``workspace.hash`` answers *before* then *after*; ``workspace.execute``
    and ``workspace.git.commit`` answer as given."""

    def __init__(self, before, after, commit=None):
        self.hashes = [before, after]
        self.commit = commit or {"commit": "c" * 40, "parent": "p" * 40, "files": []}
        self.requests: list[tuple[str, dict]] = []

    async def request(self, subject, payload, timeout=5.0):
        self.requests.append((subject, payload))
        if subject == "workspace.hash":
            now = self.hashes.pop(0)
            return {
                "files": [
                    {"path": p, "status": "present", "sha256": now[p]}
                    for p in payload["paths"]
                    if p in now
                ]
            }
        if subject == "workspace.execute":
            return {"exit_code": 1, "stdout": "1 problem left\n", "stderr": ""}
        if subject == "workspace.git.commit":
            return self.commit
        raise AssertionError(subject)

    def subjects(self):
        return [s for s, _p in self.requests]


@pytest.fixture(autouse=True)
def _announced(monkeypatch):
    monkeypatch.setattr(daemon_liveness, "announces", lambda subject, *a, **k: True)

    async def box(ctx):
        return {"mode": "host"}, None

    monkeypatch.setattr(delivery_commands, "sandbox_box", box)


def _ctx(daemon, writes, folders=None, root=None, **extra: Any):
    evidence = {
        "workspace_root": "/repo/.git/fabrique-worktrees/fabrique__task-7",
        "workspace_writes": [_write(p, "s") for p in writes],
        "git": {
            "repository": "/repo",
            "branch": "fabrique/task-7",
            "commit": "a" * 40,
            "parent": "p" * 40,
        },
        **extra,
    }
    ctx = project_profile.Context(daemon, {"id": 3}, evidence, None)
    ctx._company = {"id": None, "overrides": {}, "installs": {}}
    ctx._profile = root or {"stack": None, "source": {}}
    ctx._folders = folders if folders is not None else [{"folder": "web", **NODE}]
    return ctx, evidence


def test_the_fix_is_committed_apart_and_becomes_the_delivery_s_commit():
    daemon = _Stub(
        before={"web/src/a.ts": "1", "web/src/b.ts": "2"},
        after={"web/src/a.ts": "1", "web/src/b.ts": "3"},
    )
    ctx, evidence = _ctx(daemon, ["web/src/a.ts", "web/src/b.ts", "web/README.md"])
    asyncio.run(delivery_autofix.run(ctx))
    assert daemon.subjects() == [
        "workspace.hash",
        "workspace.execute",
        "workspace.hash",
        "workspace.git.commit",
    ]
    command = daemon.requests[1][1]["command"]
    assert command == "cd web && npx --no-install eslint --fix -- src/a.ts src/b.ts"
    commit = daemon.requests[3][1]
    assert commit["paths"] == ["web/src/b.ts"] and commit["branch"] == "fabrique/task-7"
    assert "Fabrique-Autofix: eslint" in commit["message"]
    record = evidence["autofix"]
    assert record["fixed"] == ["web/src/b.ts"] and record["commit"] == "c" * 40
    assert record["runs"][0]["exit_code"] == 1  # Errors left: the static checks' job.
    assert evidence["git"]["commit"] == "c" * 40
    assert evidence["git"]["agent_commit"] == "a" * 40
    assert "web/src/b.ts" in delivery_autofix.note(evidence)
    names = [c["name"] for c in required_checks.missing(["web/src/b.ts"], evidence, [])]
    assert required_checks.AUTOFIX_COMMITTED not in names


def test_nothing_changed_is_no_commit():
    same = {"web/src/a.ts": "1"}
    daemon = _Stub(before=same, after=dict(same))
    ctx, evidence = _ctx(daemon, ["web/src/a.ts"])
    asyncio.run(delivery_autofix.run(ctx))
    assert "workspace.git.commit" not in daemon.subjects()
    assert evidence["autofix"]["fixed"] == [] and evidence["git"]["commit"] == "a" * 40


def test_a_fix_the_daemon_could_not_commit_leaves_the_delivery_unverifiable():
    daemon = _Stub(
        before={"web/src/a.ts": "1"},
        after={"web/src/a.ts": "2"},
        commit={"error": {"status": 409, "message": "the task's worktree is not here"}},
    )
    ctx, evidence = _ctx(daemon, ["web/src/a.ts"])
    asyncio.run(delivery_autofix.run(ctx))
    assert evidence["autofix"]["not_committed"] == "the task's worktree is not here"
    assert evidence["git"]["commit"] == "a" * 40
    (check,) = [
        c
        for c in required_checks.missing(["web/src/a.ts"], evidence, [])
        if c["name"] == required_checks.AUTOFIX_COMMITTED
    ]
    assert check["outcome"] == "unverifiable"


def test_acceptance_tests_and_qa_s_own_task_are_never_fixed():
    daemon = _Stub(before={}, after={})
    guarded = {"test_hashes": {"web/src/a.test.ts": "h"}}
    ctx, evidence = _ctx(daemon, ["web/src/a.test.ts"], acceptance=guarded)
    asyncio.run(delivery_autofix.run(ctx))
    assert daemon.requests == [] and "autofix" not in evidence
    qa = {"kind": "acceptance_tests"}
    ctx, evidence = _ctx(daemon, ["web/src/b.ts"], acceptance=qa)
    asyncio.run(delivery_autofix.run(ctx))
    assert daemon.requests == [] and "autofix" not in evidence


def test_without_a_task_branch_or_the_announcement_nothing_runs(monkeypatch):
    daemon = _Stub(before={}, after={})
    ctx, evidence = _ctx(daemon, ["web/src/a.ts"])
    evidence["git"] = {}
    asyncio.run(delivery_autofix.run(ctx))
    assert (
        daemon.requests == [] and "Git workflow off" in evidence["autofix"]["skipped"]
    )
    monkeypatch.setattr(daemon_liveness, "announces", lambda *a, **k: None)
    ctx, evidence = _ctx(daemon, ["web/src/a.ts"])
    asyncio.run(delivery_autofix.run(ctx))
    assert daemon.requests == [] and "announce" in evidence["autofix"]["skipped"]


def test_only_the_project_s_declared_eslint_or_ruff_fixes():
    assert delivery_autofix.fixer(NODE)[0] == "eslint"
    assert delivery_autofix.fixer({**NODE, "lint_script": "biome lint src"}) is None
    assert delivery_autofix.fixer({**NODE, "declared": []}) is None
    ruff = {"lint": "poetry run python -m ruff check .", "declared": ["lint"]}
    assert delivery_autofix.fixer(ruff)[1] == (
        "poetry run python -m ruff check --fix --quiet --"
    )
    root = {"stack": "python", **ruff, "source": {"lint": "detected"}}
    places = [
        {"folder": "", "profile": root, "files": ["app.py", "notes.md", "x y.py"]}
    ]
    (entry,) = delivery_autofix.plan(places, set())
    assert entry["command"].endswith("-- app.py 'x y.py'")
    assert entry["files"] == ["app.py", "x y.py"]
