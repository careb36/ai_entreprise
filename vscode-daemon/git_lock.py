"""The ``index.lock`` a timed-out git run of the daemon's own left behind (issue #900).

``git_workspace.run_git`` kills git at its timeout. A git killed while it
held the index leaves ``<git dir>/index.lock``, and every later git command
in that worktree (or the person's checkout) fails with "Another git process
seems to be running" until a person removes it.

The lock is removed only when all of this holds, else it is left and the
error says so:

- it was not there when the daemon's run started (``watch``), so it is not
  someone else's;
- it is there after the kill and was written no earlier than the run started;
- no other git process is running on this machine (``other_git_running``):
  one that is might hold it. When that cannot be told (no ``pgrep``), nothing
  is removed.

The git dir is found from the files (git's record of a La Fabrique worktree,
``.git`` a folder, or a ``gitdir:`` pointer), never by running git again.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional

import git_boundary

LOCK_NAME = "index.lock"
# A file system's mtime may be coarser than the clock the run was timed by.
MTIME_SLACK_SECONDS = 2.0


def git_dir(cwd: Path) -> Optional[Path]:
    """The git dir of the repository or worktree *cwd* lies in, from its ``.git``
    (from git's own record for a worktree La Fabrique made)."""
    recorded = git_boundary.recorded_git_dir(cwd)
    if recorded is not None:
        return recorded
    for folder in (cwd, *cwd.parents):
        dot = folder / ".git"
        if dot.is_dir():
            return dot
        if dot.is_file():
            try:
                line = dot.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                return None
            if not line.startswith("gitdir:"):
                return None
            target = Path(line[len("gitdir:"):].strip())
            return target if target.is_absolute() else (folder / target)
    return None


def watch(cwd: Path) -> Optional[tuple[Path, float]]:
    """``(lock path, started)`` when *cwd*'s index lock is absent now; ``None`` otherwise."""
    found = git_dir(Path(cwd))
    if found is None:
        return None
    lock = found / LOCK_NAME
    return None if os.path.lexists(lock) else (lock, time.time())


def other_git_running() -> bool:
    """Whether a git process runs on this machine; ``True`` when it cannot be told."""
    try:
        if os.name == "nt":
            listed = subprocess.run(  # noqa: S603 - fixed argv, no shell.
                ["tasklist", "/FI", "IMAGENAME eq git.exe", "/NH"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            return listed.returncode != 0 or "git.exe" in listed.stdout.lower()
        if shutil.which("pgrep") is None:
            return True
        found = subprocess.run(  # noqa: S603 - fixed argv, no shell.
            ["pgrep", "-x", "git"], capture_output=True, timeout=10, check=False,
        )
        return found.returncode != 1  # 1: nothing matched; 0 or an error: keep the lock
    except (OSError, subprocess.SubprocessError):
        return True


def release(watched: Optional[tuple[Path, float]], running: Optional[Callable[[], bool]] = None) -> str:
    """After the daemon killed a git run: remove the index lock it left, when
    ``watch`` saw none before and nothing else may hold it. The words to add
    to the run's error ("" when there was no lock to speak of)."""
    if watched is None:
        return ""
    lock, started = watched
    try:
        info = os.lstat(lock)
    except OSError:
        return ""
    if info.st_mtime + MTIME_SLACK_SECONDS < started:
        return f"; {lock} is older than the run and was left"
    if (running or other_git_running)():
        return f"; another git process is running, so {lock} was left"
    try:
        os.unlink(lock)
    except OSError as e:
        return f"; {lock} could not be removed ({e.strerror})"
    return f"; the {LOCK_NAME} it left was removed"
