"""``workspace.git.overlap``: a conflict between task branches seen before the integration (issue #781).

Sprint 5 (2026-11-28): tasks 19 and 20 both edited ``TaskDetails.tsx`` and the
conflict surfaced only when the sprint's integration merged them. After a
delivery the daemon tells, per other task branch, whether merging would
conflict, with ``git merge-tree --write-tree``: no worktree, no ref, no
checkout touched (``vscode-daemon/git_overlap.py``). Real git in ``tmp_path``.
"""

import sys
from pathlib import Path

import pytest
from sprint_integration_helpers import _deliver
from test_git_workflow import git, repo  # noqa: F401 - repo is a fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_overlap
from git_workspace import GitError

BASE = "header\nbody\nfooter\n"


def _base(root):
    (root / "page.tsx").write_text(BASE)
    git(root, "add", "page.tsx")
    git(root, "commit", "-q", "-m", "base")


def test_a_conflict_a_clean_overlap_and_a_missing_branch(repo):  # noqa: F811
    _base(repo)
    _deliver(repo, 19, {"page.tsx": "header\nbody\nwide = 1\nfooter\n", "a.ts": "a\n"})
    _deliver(repo, 20, {"page.tsx": "header\nbody\nside = 1\nfooter\n"})
    _deliver(repo, 21, {"page.tsx": "HEADER\nbody\nfooter\n"})
    _deliver(repo, 22, {"b.ts": "b\n"})
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
    status = git(repo, "status", "--porcelain")
    reply = git_overlap.overlap(
        str(repo),
        "fabrique/task-19",
        [
            "fabrique/task-20",
            "fabrique/task-21",
            "fabrique/task-22",
            "fabrique/task-23",
            "fabrique/task-19",
            "main",
        ],
    )
    by_branch = {r["branch"]: r for r in reply["results"]}
    assert set(by_branch) == {
        "fabrique/task-20",
        "fabrique/task-21",
        "fabrique/task-22",
        "fabrique/task-23",
        "main",
    }
    assert by_branch["fabrique/task-20"]["state"] == "conflict"
    assert by_branch["fabrique/task-20"]["files"] == ["page.tsx"]
    # Different lines of the same file: clean, but changed on both sides.
    assert by_branch["fabrique/task-21"]["state"] == "clean"
    assert by_branch["fabrique/task-21"]["files"] == []
    assert by_branch["fabrique/task-21"]["shared"] == ["page.tsx"]
    assert by_branch["fabrique/task-22"]["state"] == "clean"
    assert by_branch["fabrique/task-22"]["shared"] == []
    assert by_branch["fabrique/task-23"]["state"] == "missing"
    assert by_branch["main"]["state"] == "error"
    assert reply["commit"] == git(repo, "rev-parse", "fabrique/task-19").strip()
    # Nothing was touched: refs and the checkout as they were.
    assert git(repo, "for-each-ref", "--format=%(refname) %(objectname)") == refs
    assert git(repo, "status", "--porcelain") == status


def test_an_older_git_is_unverifiable(repo, monkeypatch):  # noqa: F811
    _base(repo)
    _deliver(repo, 1, {"page.tsx": "x\n"})
    monkeypatch.setattr(git_overlap, "git_version", lambda folder: (2, 34))
    reply = git_overlap.overlap(str(repo), "fabrique/task-1", ["fabrique/task-2"])
    assert "2.38" in reply["unverifiable"]
    assert reply["results"] == [
        {
            "branch": "fabrique/task-2",
            "state": "unverifiable",
            "reason": reply["unverifiable"],
        }
    ]


def test_only_a_task_branch_that_exists(repo):  # noqa: F811
    _base(repo)
    with pytest.raises(GitError, match="not a task branch"):
        git_overlap.overlap(str(repo), "main", [])
    with pytest.raises(GitError, match="no such branch"):
        git_overlap.overlap(str(repo), "fabrique/task-5", [])
