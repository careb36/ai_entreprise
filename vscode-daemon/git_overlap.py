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

``update_from`` acts on what was observed (point 1): when a task's worktree
is prepared for its next attempt (``console_run.prepare``), the branches of
the done tasks it was seen to conflict with are merged into it on purpose,
so it builds on their change before it delivers. Always a merge, never a
rebase. A conflict ``merge-tree`` saw comes back at that merge unless a side
changed since, so the deterministic resolvers try it first
(``git_auto_resolve``: identical sides, changelog fragments, JSON keys such
as the i18n catalogues), with the same checks as at the integration. A merge
neither can make is aborted, nothing is written, and the conflicted files are
reported, never raised. The first conflict carries its ``stages`` (base,
ours, theirs and the diff3 regions of each file, at the worktree's final
``HEAD``), so the backend can ask DevOps to resolve it region by region on
the task's own branch through ``workspace.git.resolve``, verified by the
same checks as at the integration (``loop/task_branch_resolution``); without
a resolution the attempt runs as before and the sprint's integration meets
the conflict (its DevOps resolver, then a person).
"""

import asyncio
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import git_auto_resolve
import git_resolve
import lock_regen
from git_workspace import GitError, _out, merge_one, merge_state, run_git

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


def update_from(root: Path, worktree: Path, branches: Any, lock_request: Any = None) -> List[Dict[str, Any]]:
    """Merge each of *branches* into *worktree*, what git observed for each.

    ``merged`` (with the source commit, the parent and the merge commit),
    ``resolved`` (the same, a conflict resolved by rule, with each file's
    method), ``already`` (in ``HEAD``), ``missing``, ``refused`` (not a task
    branch) or ``conflict`` (aborted, with the conflicted files; ``HEAD``
    unchanged). *lock_request* is the request's ``lock_files``: a conflicted
    lock file is regenerated with it (``lock_regen``), or the conflict's own
    ``lock_files`` says why not.
    """
    locks = lock_regen.Regenerator(lock_request)
    named = list(dict.fromkeys(b for b in branches if isinstance(b, str)))[:MAX_OTHERS] if isinstance(branches, list) else []
    observed: List[Dict[str, Any]] = []
    for ref in named:
        state = merge_state(root, worktree, ref) if _TASK_BRANCH.match(ref) else "skip"
        if state != "todo":
            observed.append({"branch": ref, "state": "refused" if state == "skip" else state})
            continue
        source = _commit(root, ref)
        parent = _out(["rev-parse", "HEAD"], worktree)
        result = merge_one(worktree, ref, f"Merge {ref} (an overlapping task's branch, before this task delivers)")
        if result.returncode == 0:
            observed.append({"branch": ref, "state": "merged", "source": source, "parent": parent,
                             "commit": _out(["rev-parse", "HEAD"], worktree)})
            continue
        listed = run_git(["diff", "--name-only", "-z", "--diff-filter=U"], worktree, check=False).stdout
        branch = _out(["rev-parse", "--abbrev-ref", "HEAD"], worktree)
        how = git_auto_resolve.resolve_merge(worktree, ref, branch, locks) if listed else None
        if how:
            observed.append({"branch": ref, "state": "resolved", "source": source, "parent": parent,
                             "commit": _out(["rev-parse", "HEAD"], worktree), "resolved": how})
            continue
        run_git(["merge", "--abort"], worktree, check=False)
        observed.append({
            "branch": ref, "state": "conflict", "source": source, "parent": parent,
            "files": sorted(f for f in listed.split("\0") if f)[:MAX_FILES],
            "head_unchanged": _out(["rev-parse", "HEAD"], worktree) == parent,
            "message": ((result.stderr or "") + (result.stdout or "")).strip()[-500:],
            **({"lock_files": locks.notes} if listed and locks.notes else {}),
        })
    first = next((o for o in observed if o["state"] == "conflict"), None)
    if first is not None:
        first["stages"] = _stages(worktree, first["branch"])
    return observed


def _stages(worktree: Path, ref: str) -> Optional[List[Dict[str, Any]]]:
    """Base, ours and theirs of each file *ref*'s merge conflicts in, at the
    worktree's final ``HEAD`` (the later branches merged): the regions a
    resolver answers through ``workspace.git.resolve``, which merges again from
    that same ``HEAD``. The merge is started, read and aborted; nothing is
    written. ``None`` when it no longer conflicts or cannot be read."""
    parent = _out(["rev-parse", "HEAD"], worktree)
    result = merge_one(worktree, ref, f"Merge {ref} (read for its conflict regions)")
    try:
        if result.returncode == 0:
            # A later merge made it clean: undone, so HEAD stays as prepared.
            run_git(["reset", "-q", "--hard", parent], worktree, check=False)
            return None
        listed = run_git(["diff", "--name-only", "--diff-filter=U"], worktree, check=False).stdout
        files = [f for f in listed.splitlines() if f]
        return git_resolve.conflict_stages(worktree, files) if files else None
    finally:
        run_git(["merge", "--abort"], worktree, check=False)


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
