"""``workspace.git.commit``: commit named files, as they are on disk, on a task's branch (issue #782).

After a delivery the backend may run the project's own safe autofix (``eslint
--fix``, ``ruff check --fix``) on the files the delivery wrote, in the
sandbox, in the task's worktree. What it changed is on disk but not in the
branch, and the sprint's integration merges branches: this commits those
files, as a commit of its own whose message says it is the platform's
autofix, so a reader of the branch tells the agent's work from the
platform's.

Only on a branch La Fabrique made for a task (``fabrique/task-<id>``), in
the worktree it made for it (``git_workspace.admin_dir``); never creates a
worktree or a branch. Only the paths named, each inside the worktree; a path
outside it, or into ``.git``, is ``rejected`` and nothing else is refused for
it. Per path: ``committed`` (it changed and is in the commit), ``unchanged``
or ``rejected``. Nothing to commit is not an error: ``commit`` is ``None``.
"""

import asyncio
import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Optional

from git_workspace import COMMITTER, WORKTREES_DIR, GitError, _out, admin_dir, run_git

_TASK_BRANCH = re.compile(r"^fabrique/task-\d{1,12}$")
MAX_PATHS = 200


def _worktree(workspace_root: str, branch: str) -> Path:
    if not _TASK_BRANCH.match(branch):
        raise GitError(f"not a task branch La Fabrique made: {branch!r}")
    folder = Path(workspace_root).expanduser()
    if not folder.is_dir():
        raise GitError(f"no such folder: {workspace_root}")
    common = Path(_out(["rev-parse", "--git-common-dir"], folder))
    common = common if common.is_absolute() else (folder / common).resolve()
    path = common / WORKTREES_DIR / branch.replace("/", "__")
    if not (path / ".git").exists():
        raise GitError(f"the task's worktree is not here: {branch}")
    admin_dir(path)  # Raises unless git recorded it as La Fabrique's worktree.
    if _out(["rev-parse", "--abbrev-ref", "HEAD"], path) != branch:
        raise GitError(f"the worktree does not have {branch} checked out")
    return path


def _inside(worktree: Path, requested: Any) -> Optional[str]:
    if not isinstance(requested, str) or not requested or "\\" in requested:
        return None
    pure = PurePosixPath(requested)
    if pure.is_absolute() or ".." in pure.parts or pure.parts[:1] == (".git",):
        return None
    target = (worktree / pure).resolve()
    if worktree.resolve() not in target.parents:
        return None
    return pure.as_posix()


def commit_paths(workspace_root: str, branch: str, paths: list, message: str) -> Dict[str, Any]:
    """Commit *paths* on *branch*'s worktree; the per-path outcome and the commit."""
    worktree = _worktree(workspace_root, branch)
    named = paths[:MAX_PATHS]
    accepted = {p: _inside(worktree, p) for p in named if isinstance(p, str)}
    ok = sorted({clean for clean in accepted.values() if clean})
    parent = _out(["rev-parse", "HEAD"], worktree)
    changed: set = set()
    if ok:
        run_git(["add", "--", *ok], worktree)
        listed = _out(["diff", "--cached", "--name-only", "--", *ok], worktree)
        changed = {line for line in listed.splitlines() if line}
    commit = None
    if changed:
        name, email = COMMITTER
        run_git(
            ["-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
             "commit", "--no-verify", "-m", message or "La Fabrique: autofix", "--", *sorted(changed)],
            worktree,
        )
        commit = _out(["rev-parse", "HEAD"], worktree)
    files = []
    for requested in named:
        clean = accepted.get(requested) if isinstance(requested, str) else None
        status = "rejected" if not clean else "committed" if clean in changed else "unchanged"
        files.append({"path": requested, "status": status})
    return {"branch": branch, "worktree": str(worktree), "parent": parent, "commit": commit, "files": files}


async def handle_commit(nc, msg, reply, request_body) -> None:
    """``workspace.git.commit`` → the commit and per-path outcome, or ``{"error": {status, message}}``."""
    data = request_body(msg)
    root, branch, paths = data.get("workspace_root"), data.get("branch"), data.get("paths")
    if not isinstance(root, str) or not isinstance(branch, str) or not isinstance(paths, list):
        body = {"error": {"status": 400, "message": "workspace_root, branch and paths are required."}}
    else:
        try:
            body = await asyncio.to_thread(commit_paths, root, branch, paths, str(data.get("message") or ""))
        except GitError as e:
            body = {"error": {"status": 409, "message": str(e)}}
    await reply(nc, msg, body)


HANDLERS = (("workspace.git.commit", handle_commit),)
