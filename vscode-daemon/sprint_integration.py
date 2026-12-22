"""A sprint's task branches joined into one branch, the way a release is cut.

With the company's Git workflow on, each task is a branch
(``fabrique/task-<id>``, ``git_workspace.deliver``). When the sprint closes
the backend asks for ``workspace.git.integrate``: the branch
``fabrique/sprint-<id>`` is started from the company's base (or the commit
the repository has checked out), as its remote has it when the local copy is
behind (``git_base``; a branch started earlier gets that base merged in
first), in a worktree under the repository's git
directory like a task's, and the task branches are merged into it in the
order the backend names (their dependencies first). The person's checkout,
index and branch are never touched; nothing is pushed.

The answer is what git observed: the merges made, the branches already in
or missing, and every merge git could not make on its own, with the
conflicted files and the conflict hunks as git printed them (issue #781).
Before a conflict is reported, the deterministic resolvers try it
(``git_auto_resolve``: identical sides, union of changelog fragments and of
JSON keys); a merge they resolve whole is committed and named in
``resolved``. A conflicted merge is aborted and skipped, and the branches
after it are still merged, except those that build on it (the request's
``depends_on``, transitively: ``skipped``); always a merge, never a rebase.
``conflict`` is the first conflict, with the stages a resolver reads, and
``conflicts`` every one. Running the same request again picks up where it
stopped: a branch already merged is skipped, so a published integration
branch only ever moves forward.

``sources`` names the commit each task branch pointed at when it was read
(once: that commit is the one checked and merged),
and ``test_worktree`` is a detached worktree at the integrated commit, of
this attempt only (the backend's ``attempt`` token): the suite runs there, so
neither a later integration nor a retry of this one changes what it tested.
``changed_files`` lists the files the sprint branch changed against the base
(the backend judges the merged tree's type check and lint on them, #781
point 4). Asked for a ``baseline``, ``base_worktree`` is a detached worktree
at ``base_commit``, the base they are listed against, of this attempt only:
the backend runs the same checks there, so an error the base already had is
told from one the sprint caused. ``ancestry`` answers, for each commit the request names in its own
``ancestry`` (the committed conflict resolutions), whether it is still in the
branch's history and whether a later commit says it reverts it (point 7).
"""

from __future__ import annotations

import asyncio
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict

import forge_gate
import git_auto_resolve
import git_base
import git_resolve
import lock_regen
import merge_mark
from git_workspace import GitError, merge_one, run_git, valid_branch, worktree_for

SPRINT_BRANCH_PREFIX = "fabrique/sprint-"
TASK_BRANCH_PREFIX = "fabrique/task-"
# The conflict hunks a person reads to decide; the files are always listed in full.
MAX_HUNKS_CHARS = 20_000
# The hunks of each conflict after the first, which a resolver reads only once it is first.
MAX_OTHER_HUNKS_CHARS = 4_000
MAX_BRANCHES = 200
# Detached worktrees kept per sprint branch, the newest first (an attempt may
# make two: the integrated commit and its base).
KEEP_SNAPSHOTS = 6
# A snapshot this recent is never removed: its suite may be about to start.
SNAPSHOT_GRACE_SECONDS = 600
# Snapshot paths a command is running in now (``while_active``), with a count.
_ACTIVE: Dict[str, int] = {}
_ACTIVE_LOCK = threading.Lock()
# The files the sprint changed, and the resolution commits checked, per reply.
MAX_CHANGED_FILES = 5000
MAX_ANCESTRY = 50
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _resolve(root: Path, worktree: Path, ref: str):
    """``(state, commit)``: the branch's tip read once, and whether HEAD holds it.

    The same commit is checked, merged and recorded, so a delivery that moves
    the task branch meanwhile is neither recorded unmerged nor merged unrecorded.
    """
    if not (valid_branch(ref) and ref.startswith(TASK_BRANCH_PREFIX)):
        return "skip", None
    tip = run_git(["rev-parse", "--verify", "--quiet", f"refs/heads/{ref}^{{commit}}"], root, check=False)
    commit = tip.stdout.strip()
    if tip.returncode != 0 or not commit:
        return "missing", None
    if run_git(["merge-base", "--is-ancestor", commit, "HEAD"], worktree, check=False).returncode == 0:
        return "already", commit
    return "todo", commit


def _snapshot_key(path) -> str:
    return str(Path(path).expanduser().resolve())


def while_active(path, fn, *args):
    """``fn(*args)`` with *path* marked in use, so no integration prunes it meanwhile.

    The daemon runs every ``workspace.execute`` through this: a suite whose
    backend went away keeps its snapshot until it ends.
    """
    key = _snapshot_key(path) if path else None
    if key:
        with _ACTIVE_LOCK:
            _ACTIVE[key] = _ACTIVE.get(key, 0) + 1
    try:
        return fn(*args)
    finally:
        if key:
            with _ACTIVE_LOCK:
                _ACTIVE[key] -= 1
                if not _ACTIVE[key]:
                    del _ACTIVE[key]


def is_active(path) -> bool:
    """Whether a command is running in *path* now (``while_active``)."""
    with _ACTIVE_LOCK:
        return _snapshot_key(path) in _ACTIVE


def _prunable(path: Path) -> bool:
    with _ACTIVE_LOCK:
        if _snapshot_key(path) in _ACTIVE:
            return False
    try:
        return time.time() - path.stat().st_mtime > SNAPSHOT_GRACE_SECONDS
    except OSError:
        return True


def snapshot_worktree(worktree: Path, root: Path, commit: str, attempt: str = "") -> Path:
    """A detached worktree at *commit* beside the branch's, of this attempt only.

    Each attempt gets its own (``<branch worktree>@<commit>-<attempt>``), so
    no other attempt resets, cleans or removes the files its suite runs on.
    Beyond the newest ``KEEP_SNAPSHOTS``, older ones are removed, never one a
    command is running in (``while_active``) or one younger than
    ``SNAPSHOT_GRACE_SECONDS`` (its suite may not have started yet).
    """
    if not re.fullmatch(r"[0-9a-z]{1,32}", attempt or ""):
        attempt = secrets.token_hex(4)
    path = worktree.parent / f"{worktree.name}@{commit[:12]}-{attempt}"
    run_git(["worktree", "prune"], root, check=False)
    if (path / ".git").exists():
        raise GitError(f"the snapshot of attempt {attempt} already exists")
    run_git(["worktree", "add", "--detach", str(path), commit], root)
    older = sorted(
        (p for p in worktree.parent.glob(f"{worktree.name}@*") if p != path),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in older[KEEP_SNAPSHOTS - 1 :]:
        if _prunable(old):
            run_git(["worktree", "remove", "--force", str(old)], root, check=False)
    return path


def _head(worktree: Path) -> str:
    return run_git(["rev-parse", "HEAD"], worktree).stdout.strip()


def _conflict(worktree: Path, ref: str, result, full: bool = True) -> Dict[str, Any]:
    """What git observed at a merge it could not make; *full* adds each file's stages."""
    files = [f for f in run_git(["diff", "--name-only", "--diff-filter=U"], worktree, check=False).stdout.splitlines() if f]
    hunks = run_git(["diff"], worktree, check=False).stdout if files else ""
    limit = MAX_HUNKS_CHARS if full else MAX_OTHER_HUNKS_CHARS
    return {
        "branch": ref,
        "files": files,
        "hunks": hunks[:limit],
        "hunks_truncated": len(hunks) > limit,
        # Base, ours and theirs of each file: what a resolver reads (git_resolve, #781).
        "stages": git_resolve.conflict_stages(worktree, files) if full else None,
        # git's own words: a conflict, or another reason it refused (an untracked file in the way).
        "message": ((result.stderr or "") + (result.stdout or "")).strip()[-2000:],
    }


def _merge(worktree: Path, tip: str, ref: str, branch: str, full: bool, locks: lock_regen.Regenerator):
    """``(commit, resolved, conflict)``: the merge of *tip* made by git or by a
    deterministic resolver (``git_auto_resolve``), or the conflict, aborted."""
    with merge_mark.merging(worktree, tip):
        return _merge_marked(worktree, tip, ref, branch, full, locks)


def _merge_marked(worktree: Path, tip: str, ref: str, branch: str, full: bool, locks: lock_regen.Regenerator):
    result = merge_one(worktree, tip, f"Merge {ref} into {branch}")
    if result.returncode == 0:
        return _head(worktree), None, None
    report = _conflict(worktree, ref, result, full)
    resolved = git_auto_resolve.resolve_merge(worktree, ref, branch, locks)
    if resolved:
        return _head(worktree), resolved, None
    if locks.notes and report["files"]:  # Why a lock file waits, or is a person's (issue #1014).
        report["lock_files"] = locks.notes
    run_git(["merge", "--abort"], worktree, check=False)
    return None, None, report


def changed_files(worktree: Path, base: str, commit: str) -> Dict[str, Any]:
    """The files *commit* changed against *base*, as git lists them."""
    listed = run_git(["diff", "--name-only", "-z", "--no-renames", base, commit], worktree, check=False)
    if listed.returncode != 0:
        return {"changed_files": None}
    files = [f for f in listed.stdout.split("\0") if f]
    return {"changed_files": files[:MAX_CHANGED_FILES], "changed_files_truncated": len(files) > MAX_CHANGED_FILES}


def _baseline(worktree: Path, root: Path, base_commit: str, attempt: str) -> Dict[str, Any]:
    """``base_commit`` and a detached worktree at it, beside the attempt's own."""
    token = f"{attempt[:31]}b" if re.fullmatch(r"[0-9a-z]{1,32}", attempt or "") else ""
    try:
        path = snapshot_worktree(worktree, root, base_commit, token)
    except GitError:  # The same request sent again: the base gets a token of its own.
        path = snapshot_worktree(worktree, root, base_commit, "")
    return {"base_commit": base_commit, "base_worktree": str(path)}


def ancestry(worktree: Path, commits: Any) -> list:
    """Per commit named: ``in_history``, ``reverted`` (a later commit says
    "This reverts commit <sha>", as ``git revert`` writes), ``not_in_history``,
    or ``absent`` (no such object here: not guessed)."""
    named = [c for c in commits if isinstance(c, str) and _SHA.fullmatch(c)] if isinstance(commits, list) else []
    observed = []
    for commit in list(dict.fromkeys(named))[:MAX_ANCESTRY]:
        if run_git(["cat-file", "-e", f"{commit}^{{commit}}"], worktree, check=False).returncode != 0:
            observed.append({"commit": commit, "state": "absent"})
        elif run_git(["merge-base", "--is-ancestor", commit, "HEAD"], worktree, check=False).returncode != 0:
            observed.append({"commit": commit, "state": "not_in_history"})
        else:
            reverts = run_git(
                ["log", "--format=%H", "--fixed-strings", f"--grep=This reverts commit {commit}", f"{commit}..HEAD"],
                worktree, check=False,
            ).stdout.split()
            observed.append({"commit": commit, "state": "reverted" if reverts else "in_history",
                             **({"reverted_by": reverts[-1]} if reverts else {})})
    return observed


def _depends(spec: Dict[str, Any]) -> Dict[str, set]:
    """Each branch's dependencies, transitively, from the request's ``depends_on``."""
    direct = spec.get("depends_on") if isinstance(spec.get("depends_on"), dict) else {}
    graph = {str(k): {str(d) for d in v} for k, v in direct.items() if isinstance(v, list)}
    closed: Dict[str, set] = {}
    for start in graph:
        seen, todo = set(), list(graph[start])
        while todo:
            dep = todo.pop()
            if dep not in seen and dep != start:
                seen.add(dep)
                todo.extend(graph.get(dep, ()))
        closed[start] = seen
    return closed


def _queue(worktree: Path, branch: str, todo: list, depends: Dict[str, set], locks: lock_regen.Regenerator):
    """Merge each ``(ref, tip)`` of *todo*; a conflicted branch is skipped and
    the next ones still merged, except its dependents (``skipped``).

    Passes repeat while one merges something: a dependent skipped before is
    tried once what it builds on is in. The last pass merged nothing, so its
    conflict reports are against the branch as it stands (the first carries
    the stages a resolver reads)."""
    merged, resolved, conflicts, skipped = [], [], [], []
    while todo:
        blocked: Dict[str, list] = {}
        conflicts, skipped, still = [], [], []
        for ref, tip in todo:
            after = sorted({root for dep in depends.get(ref, ()) for root in blocked.get(dep, ())})
            if after:
                blocked[ref] = after
                skipped.append({"branch": ref, "after": after})
                still.append((ref, tip))
                continue
            commit, how, report = _merge(worktree, tip, ref, branch, full=not conflicts, locks=locks)
            if report is not None:
                blocked[ref] = [ref]
                conflicts.append(report)
                still.append((ref, tip))
                continue
            merged.append({"branch": ref, "source": tip, "commit": commit, **({"resolved": how} if how else {})})
            if how:
                resolved.append({"branch": ref, "commit": commit, "files": how})
        if len(still) == len(todo):
            break
        todo = still
    return merged, resolved, conflicts, skipped


def integrate(workspace_root: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Merge *spec*'s ``merge`` branches, in order, into *spec*'s ``branch``.

    *spec*: ``branch`` (``fabrique/sprint-<id>``), ``base`` (where it starts
    when it does not exist yet: a branch or a commit; empty for what the
    repository has checked out), ``merge`` (the task branches in the order
    to merge them), ``depends_on`` (branch -> the branches it builds on) and
    ``lock_files`` (how a conflicted lock file is regenerated, ``lock_regen``).
    """
    branch = str(spec.get("branch") or "")
    if not (valid_branch(branch) and branch.startswith(SPRINT_BRANCH_PREFIX)):
        raise GitError(f"not a sprint branch La Fabrique writes: {branch!r}")
    refs = [str(r) for r in (spec.get("merge") or [])][:MAX_BRANCHES]
    folder = Path(workspace_root).expanduser()
    if not folder.is_dir():
        raise GitError(f"the project folder does not exist on this machine: {workspace_root}")
    root = Path(run_git(["rev-parse", "--show-toplevel"], folder).stdout.strip())
    base = str(spec.get("base") or "HEAD")
    # The base as its remote has it when the local copy is behind (git_base).
    policy = forge_gate.of(spec)
    base_commit, base_status = git_base.start_point(root, base, policy)
    worktree = worktree_for(root, branch, base_commit)
    # A merge a stopped daemon left half made is dropped; one it did not start refuses the request.
    with merge_mark.holding(worktree):
        return _integrate(root, worktree, spec, branch, refs, base, policy, base_commit, base_status)


def _integrate(root: Path, worktree: Path, spec: Dict[str, Any], branch: str, refs: list, base: str,
               policy: str, base_commit: str, base_status: Dict[str, Any]) -> Dict[str, Any]:
    locks = lock_regen.Regenerator(spec.get("lock_files"))
    start = _head(worktree)
    already, missing, refused = [], [], []
    merged, resolved, conflicts, skipped = [], [], [], []
    sources: Dict[str, str] = {}
    base_merge = None
    not_attempted: list = []
    if run_git(["merge-base", "--is-ancestor", base_commit, "HEAD"], worktree, check=False).returncode != 0:
        # A branch started earlier lacks what the base gained since: merged in
        # first, as a pull request's "update branch" does, so it only moves forward.
        ref = str(base_status.get("started_from") or base)
        commit, how, report = _merge(worktree, base_commit, ref, branch, full=True, locks=locks)
        if report is not None:
            # Every task branch builds on the base: none is attempted.
            conflicts.append(report)
            not_attempted, refs = list(refs), []
        else:
            base_merge = {"branch": ref, "source": base_commit, "commit": commit, **({"resolved": how} if how else {})}
            if how:
                resolved.append({"branch": ref, "commit": commit, "files": how})
    todo = []
    for ref in refs:
        state, tip = _resolve(root, worktree, ref)
        if state == "skip":
            refused.append(ref)
        elif state == "missing":
            missing.append(ref)
        else:
            sources[ref] = tip
            if state == "already":
                already.append(ref)
            else:
                todo.append((ref, tip))
    if todo:
        merged, done, conflicts, skipped = _queue(worktree, branch, todo, _depends(spec), locks)
        resolved += done
    conflict = conflicts[0] if conflicts else None
    commit = _head(worktree)
    attempt = str(spec.get("attempt") or "")
    return {
        "ok": conflict is None,
        "repository": str(root),
        "branch": branch,
        "base": base,
        "worktree": str(worktree),
        # Where the branch stood before this request, and where it stands now.
        "start": start,
        "commit": commit,
        # Every requested branch merged or already in: nothing missing or refused.
        "complete": conflict is None and not missing and not refused,
        "test_worktree": str(snapshot_worktree(worktree, root, commit, attempt)) if conflict is None else None,
        # The base the sprint is compared with, to run the same checks on (#781 point 4).
        **(_baseline(worktree, root, base_commit, attempt) if spec.get("baseline") and conflict is None else {}),
        "sources": sources,
        "merged": merged,
        "already_merged": already,
        "missing": missing,
        "refused": refused,
        # The first conflict (with its stages), and every one (issue #781).
        "conflict": conflict,
        "conflicts": conflicts,
        # Branches left out because one they build on stopped at a conflict.
        "skipped": skipped,
        # Conflicts resolved by rule and committed (git_auto_resolve): per merge, each file's method.
        "resolved": resolved,
        "not_attempted": not_attempted,
        # What the sprint changed against its base, and the resolutions' ancestry (#781).
        **changed_files(worktree, base_commit, commit),
        "ancestry": ancestry(worktree, spec.get("ancestry")),
        # Where the base stood here and at its remote, and its merge into an older branch.
        "base_status": base_status,
        "base_merge": base_merge,
        # The forge policy applied, and whether a remote was contacted (issue #727).
        "forge_policy": policy,
        "remote_contacted": bool(base_status.get("remote_contacted")),
    }


async def handle_integrate(nc, msg, reply, request_body) -> None:
    """``workspace.git.integrate`` → the integration's observation, or ``{"error": {status, message}}``."""
    data = request_body(msg)
    try:
        body = await asyncio.to_thread(integrate, str(data.get("workspace_root") or ""), data)
    except GitError as e:
        body = {"error": {"status": 409, "message": str(e)}}
    await reply(nc, msg, body)
