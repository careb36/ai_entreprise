"""The ``index.lock`` a timed-out git run of the daemon's own left (issue #900):
removed only when it was not there before, was written during the run and no
other git is running; otherwise left, and the error says so."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import git_lock
import git_workspace
import pytest

GIT = ["git", "-c", "user.name=Fabrique Test", "-c", "user.email=test@localhost"]


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run([*GIT, "init", "-q", str(root)], check=True)
    return root


def test_the_lock_a_killed_run_left_is_removed(repo):
    watched = git_lock.watch(repo)
    (repo / ".git" / "index.lock").write_text("")

    said = git_lock.release(watched, running=lambda: False)

    assert "was removed" in said
    assert not (repo / ".git" / "index.lock").exists()


def test_a_lock_that_was_there_before_the_run_is_left(repo):
    (repo / ".git" / "index.lock").write_text("")

    assert git_lock.watch(repo) is None
    assert git_lock.release(None, running=lambda: False) == ""
    assert (repo / ".git" / "index.lock").exists()


def test_a_lock_is_left_while_another_git_runs(repo):
    watched = git_lock.watch(repo)
    (repo / ".git" / "index.lock").write_text("")

    said = git_lock.release(watched, running=lambda: True)

    assert "another git process is running" in said
    assert (repo / ".git" / "index.lock").exists()


def test_a_lock_older_than_the_run_is_left(repo):
    lock = repo / ".git" / "index.lock"
    watched = (lock, time.time())
    lock.write_text("")
    old = time.time() - 3600
    os.utime(lock, (old, old))

    assert "older than the run" in git_lock.release(watched, running=lambda: False)
    assert lock.exists()


def test_a_linked_worktree_s_lock_is_found_through_its_pointer(repo, tmp_path):
    (repo / "a.txt").write_text("a\n")
    subprocess.run([*GIT, "-C", str(repo), "add", "a.txt"], check=True)
    subprocess.run([*GIT, "-C", str(repo), "commit", "-qm", "a"], check=True)
    tree = tmp_path / "tree"
    subprocess.run([*GIT, "-C", str(repo), "worktree", "add", "-q", str(tree)], check=True)
    (tree / "sub").mkdir()

    lock, _ = git_lock.watch(tree / "sub")

    assert lock.parent.resolve() == (repo / ".git" / "worktrees" / "tree").resolve()
    assert lock.name == "index.lock"


def test_run_git_removes_the_lock_its_own_timed_out_run_left(repo, monkeypatch):
    def hung(argv, **kwargs):
        (repo / ".git" / "index.lock").write_text("")
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(git_workspace.subprocess, "run", hung)
    monkeypatch.setattr(git_lock, "other_git_running", lambda: False)

    with pytest.raises(git_workspace.GitError, match="took more than 1 s; the index.lock it left was removed"):
        git_workspace.run_git(["add", "-A"], repo, timeout=1)
    assert not (repo / ".git" / "index.lock").exists()


def test_a_folder_outside_any_repository_watches_nothing(tmp_path):
    assert git_lock.watch(tmp_path) is None
