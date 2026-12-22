"""Whose merge is in progress in a worktree: the daemon's own, or a person's (issue #1014).

A merge the daemon starts can stay open for minutes while a lock file is
regenerated (``lock_regen``), so a daemon stopped then leaves it half made.
A person may also open the sprint's worktree to resolve, with git, a conflict
that was left to them. Only the first may be dropped.

Before a merge starts, the commit it merges is written to ``MARK`` in the
worktree's own git dir, never in its tree; the mark goes once the merge ended.
``holding`` keeps the worktree to one request of this daemon at a time and, at
its start, aborts a merge in progress only when the mark names its
``MERGE_HEAD``. Any other merge in progress is refused, with nothing changed.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, Set

from git_workspace import GitError, admin_dir, run_git

MARK = "fabrique-merge"
_HELD: Set[str] = set()
_LOCK = threading.Lock()


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None


def _drop(worktree: Path, admin: Path) -> None:
    """Abort the marked merge when it is still open, then clear the mark."""
    if _read(admin / "MERGE_HEAD") is not None:
        run_git(["merge", "--abort"], worktree)  # Raises when it could not: the mark then stays.
    (admin / MARK).unlink(missing_ok=True)


@contextmanager
def holding(worktree: Path) -> Iterator[None]:
    """*worktree* for one request; ``GitError`` when another has it or a merge
    this daemon did not start is in progress there."""
    key = str(worktree.resolve())
    with _LOCK:
        if key in _HELD:
            raise GitError(f"another request is merging in {worktree}; try again once it ends")
        _HELD.add(key)
    try:
        admin = admin_dir(worktree)
        merging, mark = _read(admin / "MERGE_HEAD"), _read(admin / MARK)
        if merging is not None and merging != mark:
            raise GitError(
                f"a merge La Fabrique did not start is in progress in {worktree}; nothing was changed: "
                "commit it or abort it there (git merge --abort), then try again")
        if mark is not None:
            _drop(worktree, admin)
        yield
    finally:
        with _LOCK:
            _HELD.discard(key)


@contextmanager
def merging(worktree: Path, tip: str) -> Iterator[None]:
    """The merge of the commit *tip*, marked as the daemon's until it ends; one
    still open at the end (git stopped by its time limit) is aborted."""
    admin = admin_dir(worktree)
    (admin / MARK).write_text(f"{tip}\n", encoding="utf-8")
    try:
        yield
    finally:
        _drop(worktree, admin)
