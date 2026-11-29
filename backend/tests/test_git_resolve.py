"""``workspace.git.resolve``: a sprint conflict resolved, verified, all or nothing (issue #781).

Sprint 5 (2026-11-28): tasks 19 and 20 both edited ``TaskDetails.tsx``;
resolving by hand with ``git checkout --ours`` took one side's whole file and
silently dropped task 19's change in a hunk that had merged cleanly. The
daemon commits a resolution only when no marker is left, the file parses
and every line both branches added is still there (``vscode-daemon/git_resolve.py``).
Real git in ``tmp_path``.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vscode-daemon"))
import git_resolve
import git_workspace
import sprint_integration
import sprint_integration_helpers
from sprint_integration_helpers import _deliver
from test_git_workflow import git

repo = sprint_integration_helpers.repo

BASE = "header\nloading = 'max-w-2xl'\nbody\nfooter\n"
# Task 1 widens the loading state and adds a line after the body.
ONE = "header\nloading = 'max-w-3xl'\nbody\nside = True\nfooter\n"
# Task 2 adds a different line after the body: a conflict with task 1's.
TWO = "header\nloading = 'max-w-2xl'\nbody\nwide = True\nfooter\n"


def _conflicted(repo):
    (repo / "page.py").write_text(BASE)
    git(repo, "add", "page.py")
    git(repo, "commit", "-q", "-m", "base")
    _deliver(repo, 1, {"page.py": ONE})
    _deliver(repo, 2, {"page.py": TWO})
    reply = sprint_integration.integrate(
        str(repo),
        {
            "branch": "fabrique/sprint-9",
            "merge": ["fabrique/task-1", "fabrique/task-2"],
        },
    )
    assert reply["conflict"]["files"] == ["page.py"]
    return reply


def test_the_conflict_report_carries_base_ours_and_theirs(repo):
    reply = _conflicted(repo)
    (stage,) = reply["conflict"]["stages"]
    assert (stage["base"], stage["ours"], stage["theirs"]) == (BASE, ONE, TWO)


def test_taking_one_side_whole_is_refused_and_nothing_is_committed(repo):
    reply = _conflicted(repo)
    before = git(repo, "rev-parse", "fabrique/sprint-9")
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "content": ONE}],
        "test",
    )
    assert result["ok"] is False and result["commit"] is None
    (page,) = result["files"]
    assert page["lost"] == {"theirs": ["wide = True"]}
    assert git(repo, "rev-parse", "fabrique/sprint-9") == before
    assert git(Path(reply["worktree"]), "status", "--porcelain") == ""


def test_markers_or_a_file_that_does_not_parse_are_refused(repo):
    _conflicted(repo)
    marked = ONE.replace(
        "side = True\n",
        "<<<<<<< ours\nside = True\n=======\nwide = True\n>>>>>>> theirs\n",
    )
    broken = ONE.replace("side = True\n", "side = True\nwide = (True\n")
    for content, problem in ((marked, "conflict marker"), (broken, "does not parse")):
        result = git_resolve.resolve(
            str(repo),
            "fabrique/sprint-9",
            "fabrique/task-2",
            [{"path": "page.py", "content": content}],
            "test",
        )
        assert result["ok"] is False and problem in " ".join(
            result["files"][0]["problems"]
        )


def test_a_resolution_that_keeps_both_sides_is_committed(repo):
    reply = _conflicted(repo)
    both = "header\nloading = 'max-w-3xl'\nbody\nside = True\nwide = True\nfooter\n"
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "content": both}],
        "DevOps",
    )
    assert result["ok"] is True and result["commit"]
    worktree = Path(reply["worktree"])
    assert (worktree / "page.py").read_text() == both
    assert git(worktree, "log", "-1", "--format=%P").count(" ") == 1  # a merge commit
    assert "resolved by DevOps" in git(worktree, "log", "-1", "--format=%B")
    again = sprint_integration.integrate(
        str(repo),
        {
            "branch": "fabrique/sprint-9",
            "merge": ["fabrique/task-1", "fabrique/task-2"],
        },
    )
    assert again["ok"] is True and again["already_merged"] == [
        "fabrique/task-1",
        "fabrique/task-2",
    ]


def test_only_the_conflicted_files_and_only_a_sprint_branch(repo):
    _conflicted(repo)
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "content": ONE}, {"path": "other.py", "content": "x\n"}],
        "t",
    )
    assert any("git merged on its own" in p for p in result["problems"])
    with pytest.raises(git_workspace.GitError, match="not a sprint branch"):
        git_resolve.resolve(str(repo), "main", "fabrique/task-2", [], "t")


def test_a_resolver_answers_region_by_region_and_the_rest_is_gits_merge(repo):
    reply = _conflicted(repo)
    (stage,) = reply["conflict"]["stages"]
    (region,) = stage["regions"]
    assert (region["ours"], region["base"], region["theirs"]) == (
        "side = True\n",
        "",
        "wide = True\n",
    )
    assert region["before"].endswith("body")
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "regions": ["side = True\nwide = True"]}],
        "DevOps",
    )
    assert result["ok"] is True, result
    text = (Path(reply["worktree"]) / "page.py").read_text()
    # Task 1's clean hunk (max-w-3xl) is git's, untouched by the resolver.
    assert (
        text
        == "header\nloading = 'max-w-3xl'\nbody\nside = True\nwide = True\nfooter\n"
    )


def test_regions_that_do_not_match_the_conflicts_are_refused(repo):
    _conflicted(repo)
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-9",
        "fabrique/task-2",
        [{"path": "page.py", "regions": ["a\n", "b\n"]}],
        "t",
    )
    assert result["ok"] is False and result["commit"] is None
    assert any("do not match" in p for p in result["problems"])


def test_a_resolution_after_the_queue_lets_its_skipped_dependents_merge(repo):
    # Task 4 merges after task 2's conflict and edits the same file: the
    # conflict is reported against the branch as it stands, so the resolution
    # applies to it; integrating again merges task 3, which builds on task 2.
    tail = "\n\n\nend\n"
    (repo / "page.py").write_text(BASE + tail)
    git(repo, "add", "page.py")
    git(repo, "commit", "-q", "-m", "base")
    _deliver(repo, 1, {"page.py": ONE + tail})
    _deliver(repo, 2, {"page.py": TWO + tail})
    _deliver(repo, 3, {"c.py": "c = 3\n"}, ["fabrique/task-2"])
    _deliver(repo, 4, {"page.py": BASE + "\n\n\nend = True\n"})
    spec = {
        "branch": "fabrique/sprint-11",
        "merge": [f"fabrique/task-{n}" for n in (1, 2, 3, 4)],
        "depends_on": {"fabrique/task-3": ["fabrique/task-2"]},
    }
    reply = sprint_integration.integrate(str(repo), spec)
    merged = [m["branch"] for m in reply["merged"]]
    assert merged == ["fabrique/task-1", "fabrique/task-4"]
    (stage,) = reply["conflict"]["stages"]
    assert "end = True" in stage["ours"]
    texts = [r["ours"] + r["theirs"] for r in stage["regions"]]
    result = git_resolve.resolve(
        str(repo),
        "fabrique/sprint-11",
        "fabrique/task-2",
        [{"path": "page.py", "regions": texts}],
        "test",
    )
    assert result["ok"] is True, result

    again = sprint_integration.integrate(str(repo), spec)

    assert again["ok"] is True and again["skipped"] == []
    assert [m["branch"] for m in again["merged"]] == ["fabrique/task-3"]
    assert (Path(again["worktree"]) / "c.py").exists()
