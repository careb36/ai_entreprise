"""``workspace.git.overlap``: whether a task branch would conflict with others, without a worktree (issue #781).

Two tasks of a sprint that edit the same lines conflict only when the sprint's
integration merges them, at the sprint's end. After a delivery the backend
asks here whether the task's branch would merge cleanly with each other task
branch of the sprint: ``git merge-tree --write-tree`` computes the merge in
git's object store alone (git 2.38 or later). No worktree, index, ref or
checkout is touched; the tree it writes is an unreferenced object git's
garbage collection removes.

Per other branch: ``clean`` or ``conflict`` with the conflicted ``files``,
and ``shared``, the files both branches changed since their merge base (a
clean merge of those may still break: a semantic conflict); ``missing``
when the branch does not exist (the task has not delivered yet); ``error``
with git's words. With a git older than 2.38 every branch is
``unverifiable``, with the reason: nothing was checked.

Only ``fabrique/task-<id>`` branches, at most ``MAX_OTHERS`` others.
"""

import asyncio
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from git_workspace import GitError, _out, run_git

_TASK_BRANCH = re.compile(r"^fabrique/task-\d{1,12}$")
_VERSION = re.compile(r"(\d+)\.(\d+)")
MIN_GIT = (2, 38)
MAX_OTHERS = 50
MAX_FILES = 100


def git_version(folder: Path) -> Optional[Tuple[int, int]]:
    """The installed git's ``(major, minor)``, or ``None`` when unreadable."""
    found = _VERSION.search(_out(["--version"], folder))
    return (int(found.group(1)), int(found.group(2))) if found else None


def _commit(folder: Path, branch: str) -> Optional[str]:
    result = run_git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"], folder, check=False)
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def _changed(folder: Path, base: str, commit: str) -> set:
    listed = _out(["diff", "--name-only", "-z", base, commit], folder)
    return {p for p in listed.split("\0") if p}


def _compare(folder: Path, mine: str, theirs: str) -> Dict[str, Any]:
    result = run_git(
        ["merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", mine, theirs],
        folder,
        check=False,
    )
    if result.returncode not in (0, 1):
        return {"state": "error", "reason": (result.stderr or result.stdout).strip()[:500] or "git merge-tree failed"}
    # -z: the tree, then each conflicted path once, NUL-terminated.
    fields = [f for f in result.stdout.split("\0") if f]
    files = sorted(dict.fromkeys(fields[1:]))
    out: Dict[str, Any] = {"state": "conflict" if result.returncode == 1 else "clean", "files": files[:MAX_FILES]}
    base = run_git(["merge-base", mine, theirs], folder, check=False).stdout.strip()
    if base:
        out["merge_base"] = base
        out["shared"] = sorted(_changed(folder, base, mine) & _changed(folder, base, theirs))[:MAX_FILES]
    return out


def overlap(workspace_root: str, branch: str, others: List[Any]) -> Dict[str, Any]:
    """Whether merging *branch* with each of *others* would conflict, and in which files."""
    if not _TASK_BRANCH.match(branch):
        raise GitError(f"not a task branch La Fabrique made: {branch!r}")
    folder = Path(workspace_root).expanduser()
    if not folder.is_dir():
        raise GitError(f"no such folder: {workspace_root}")
    mine = _commit(folder, branch)
    if mine is None:
        raise GitError(f"no such branch: {branch}")
    named = [o for o in dict.fromkeys(o for o in others if isinstance(o, str)) if o != branch][:MAX_OTHERS]
    version = git_version(folder)
    reply: Dict[str, Any] = {
        "branch": branch,
        "commit": mine,
        "git_version": ".".join(map(str, version)) if version else None,
        "results": [],
    }
    if version is None or version < MIN_GIT:
        reason = f"git {reply['git_version'] or '(unknown version)'} has no merge-tree --write-tree (2.38 or later)"
        reply["unverifiable"] = reason
        reply["results"] = [{"branch": o, "state": "unverifiable", "reason": reason} for o in named]
        return reply
    for other in named:
        if not _TASK_BRANCH.match(other):
            reply["results"].append({"branch": other, "state": "error", "reason": "not a task branch La Fabrique made"})
            continue
        theirs = _commit(folder, other)
        if theirs is None:
            reply["results"].append({"branch": other, "state": "missing"})
            continue
        reply["results"].append({"branch": other, "commit": theirs, **_compare(folder, mine, theirs)})
    return reply


async def handle_overlap(nc, msg, reply, request_body) -> None:
    """``workspace.git.overlap`` → the per-branch outcome, or ``{"error": {status, message}}``."""
    data = request_body(msg)
    root, branch, others = data.get("workspace_root"), data.get("branch"), data.get("others")
    if not isinstance(root, str) or not isinstance(branch, str) or not isinstance(others, list):
        body = {"error": {"status": 400, "message": "workspace_root, branch and others are required."}}
    else:
        try:
            body = await asyncio.to_thread(overlap, root, branch, others)
        except GitError as e:
            body = {"error": {"status": 409, "message": str(e)}}
    await reply(nc, msg, body)


HANDLERS = (("workspace.git.overlap", handle_overlap),)
