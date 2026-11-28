"""``workspace.git.commit``: the platform's autofix committed apart on a task's branch (issue #782).

The daemon commits named files as they are on disk, on a ``fabrique/task-<id>``
branch, in the worktree La Fabrique made for it, with a message of its own;
never another branch, never a path outside the worktree
(``vscode-daemon/git_commit.py``). Real git in ``tmp_path``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from test_git_workflow import daemon, git, repo  # noqa: F401 - repo is a fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_commit
from git_workspace import GitError


def _delivered(root: Path) -> Path:
    reply = daemon.deliver_files(
        str(root),
        [{"path": "src/app.ts", "content": "let x = 1\n"}],
        {"branch": "fabrique/task-7", "base": "", "message": "Task 7", "merge": []},
    )
    assert reply["ok"], reply
    return Path(reply["git"]["worktree"])


def test_the_files_the_autofix_changed_are_committed_apart(repo):  # noqa: F811
    worktree = _delivered(repo)
    (worktree / "src" / "app.ts").write_text("const x = 1\n", encoding="utf-8")
    reply = git_commit.commit_paths(
        str(repo),
        "fabrique/task-7",
        ["src/app.ts", "README.md", "../outside.txt", "/etc/passwd", ".git/config"],
        "La Fabrique autofix: eslint --fix\n\nFabrique-Autofix: eslint",
    )
    statuses = {f["path"]: f["status"] for f in reply["files"]}
    assert statuses == {
        "src/app.ts": "committed",
        "README.md": "unchanged",
        "../outside.txt": "rejected",
        "/etc/passwd": "rejected",
        ".git/config": "rejected",
    }
    assert reply["commit"] and reply["commit"] != reply["parent"]
    log = git(worktree, "log", "-2", "--format=%an|%s").splitlines()
    assert log == [
        "La Fabrique|La Fabrique autofix: eslint --fix",
        "La Fabrique|Task 7",
    ]
    assert git(worktree, "status", "--porcelain").strip() == ""


def test_nothing_changed_is_no_commit(repo):  # noqa: F811
    _delivered(repo)
    reply = git_commit.commit_paths(str(repo), "fabrique/task-7", ["src/app.ts"], "m")
    assert reply["commit"] is None
    assert reply["files"] == [{"path": "src/app.ts", "status": "unchanged"}]


def test_only_a_task_branch_with_its_worktree(repo):  # noqa: F811
    _delivered(repo)
    for branch in ("main", "fabrique/sprint-2", "fabrique/task-7/../main"):
        with pytest.raises(GitError, match="not a task branch"):
            git_commit.commit_paths(str(repo), branch, ["README.md"], "m")
    with pytest.raises(GitError, match="worktree is not here"):
        git_commit.commit_paths(str(repo), "fabrique/task-8", ["README.md"], "m")
