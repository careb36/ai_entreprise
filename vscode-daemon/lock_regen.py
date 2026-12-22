"""A conflicted lock file written again by its package manager, in the sandbox (issue #1014).

When a merge conflicts in a lock file (``lock_files``), its text is never
merged and never leaves for a model. Once every other conflicted file of the
merge is resolved, so the manifest holds no conflict, the project's package
manager regenerates it from the merged tree:

1. The merged tree (the files git merged, and the resolutions about to be
   committed) is copied to a folder of its own beside La Fabrique's worktrees,
   without a ``.git``; the lock file there is *ours*, so the versions the
   branch being merged into already chose are kept. The worktree itself is
   never given to the package manager.
2. The tool's version is read, then its command runs, both in the delivery
   sandbox the request describes: a container or bubblewrap, never the host,
   whatever the request or the daemon's floor says. The network is what the
   request says (the backend sends the dependency installs' setting) and the
   operator's own limits apply (``operator_limits``, ``FABRIQUE_COMMAND_DENY``).
3. Every file of the copy is hashed before and after. Anything but the lock
   file created, changed or removed refuses the result.
4. The new lock file must parse and hold what the merged manifest declares
   (``lock_files.problem``). Only then are its bytes put in the merge, which
   its caller commits all or nothing.

No tool, no sandbox, no network, a command that fails or a changed file: the
conflict is left to a person with the reason. ``Regenerator.notes`` says, per
lock file, its ``state`` (``waiting``, ``regenerated`` or ``person``), the
``reason`` and, once something ran, ``observed``: the command, its exit
status, the sha256 of the file before and after and the sandbox applied, all
read by the daemon.

Reference (ideas only, no code): npm resolves a conflicted lock file itself on
``npm install --package-lock-only`` once ``package.json`` is fixed by hand
(npm's "package-locks" page); Renovate and Dependabot run the package manager
on the updated manifest instead of merging, Renovate with scripts off.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import command_policy
import lock_files
import operator_limits
import sandbox
import stack_image
from git_workspace import WORKTREES_DIR, GitError, run_git

METHOD = "lock-regenerated"
MAX_LOCK_BYTES = 20_000_000
DEFAULT_SECONDS = 600
MAX_SECONDS = 900  # As ``shell_exec.MAX_COMMAND_TIMEOUT_SECONDS``.
VERSION_SECONDS = 60
OUTPUT_TAIL_CHARS = 2000
SHOWN_FILES = 10
COPY_PREFIX = "lock-"
STALE_SECONDS = 86_400
# What an observation keeps of the sandbox's report.
_SANDBOX_KEYS = ("mode", "forced_by_daemon", "network", "runtime", "image", "image_identity", "env_refused")


class _Refused(Exception):
    """Why this lock file is left to a person."""


def _tree(root: Path) -> Dict[str, str]:
    """Every entry under *root* with what it is and holds; no link is followed."""
    found: Dict[str, str] = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in [*dirs, *files]:
            path = Path(folder) / name
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                said = f"link {os.readlink(path)}"
            elif stat.S_ISDIR(mode):
                said = "folder"
            elif stat.S_ISREG(mode):
                said = f"file {mode & 0o111:o} {_sha(path.read_bytes())}"
            else:
                said = "special"
            found[path.relative_to(root).as_posix()] = said
    return found


def _is_file(tree: Dict[str, str], path: str) -> bool:
    return tree.get(path, "").startswith("file ")


class Regenerator:
    """The lock files of one request's merges, within one budget of seconds.

    *request* is the request's ``lock_files``: ``sandbox`` (as
    ``workspace.execute`` takes it) and ``timeout_seconds``, for all of them
    together. Without it nothing runs, and every lock file is a person's.
    """

    def __init__(self, request: Any = None) -> None:
        asked = request if isinstance(request, dict) else {}
        self._sandbox = asked.get("sandbox") if isinstance(asked.get("sandbox"), dict) else None
        try:
            self._left = float(min(max(int(asked.get("timeout_seconds") or DEFAULT_SECONDS), 1), MAX_SECONDS))
        except (TypeError, ValueError, OverflowError):
            self._left = float(DEFAULT_SECONDS)
        self.notes: List[Dict[str, Any]] = []
        # Merges a package manager already failed at: the queue meets the same one again.
        self._failed: Dict[str, List[Dict[str, Any]]] = {}
        self._merge = ""

    # -- what may be regenerated ------------------------------------------

    def _box(self) -> Dict[str, Any]:
        """The sandbox to run in; ``_Refused`` when it would not be one."""
        if self._sandbox is None:
            raise _Refused("the request names no sandbox to run the package manager in")
        # ``check``: a lock that cannot be resolved never resets the project's
        # install cache; the environment volume is an install's, not this one's.
        asked = {**operator_limits.limit_env(self._sandbox), "purpose": "check", "environment": False}
        try:
            box = sandbox.normalize(asked)
        except sandbox.SandboxUnavailable as exc:
            raise _Refused(f"sandbox unavailable: {exc}") from exc
        if box["mode"] == "host":
            raise _Refused("the package manager never runs on the host: choose the container sandbox")
        return asked

    def begin(self, worktree: Path, paths: List[str]) -> bool:
        """Note each lock file of the stopped merge; whether all may be regenerated
        once the merge's other conflicts are resolved."""
        self._merge = run_git(["rev-parse", "HEAD", "MERGE_HEAD"], worktree, check=False).stdout if paths else ""
        if self._merge in self._failed:
            self.notes = self._failed[self._merge]
            return False
        self.notes = []
        for path in paths:
            note: Dict[str, Any] = {"path": path, "state": "waiting",
                                    "reason": "waits until no other file of the merge is in conflict"}
            try:
                tool = lock_files.tool_for(path)
                if tool is None:
                    raise _Refused("no package manager here regenerates this lock file")
                note["tool"] = tool.name
                self._box()
                stages = run_git(["ls-files", "-u", "-z", "--", path], worktree, check=False).stdout
                sides = {entry.split("\t")[0].split()[-1] for entry in stages.split("\0") if entry}
                if not {"2", "3"} <= sides:
                    raise _Refused("one side deleted the lock file")
            except _Refused as refused:
                note.update(state="person", reason=str(refused))
            self.notes.append(note)
        return all(note["state"] == "waiting" for note in self.notes)

    # -- the copy ---------------------------------------------------------

    def _copy(self, worktree: Path, paths: List[str], resolved: Dict[str, str]) -> Path:
        """The merged tree with *resolved* in place and our side of each lock file."""
        home = worktree.parent
        if home.name != WORKTREES_DIR:
            raise GitError("not a worktree La Fabrique made")
        for old in home.glob(f"{COPY_PREFIX}*"):  # Left by a daemon that was killed.
            if time.time() - old.lstat().st_mtime > STALE_SECONDS:
                shutil.rmtree(old, ignore_errors=True)
        copy = home / f"{COPY_PREFIX}{uuid.uuid4().hex[:12]}"
        copy.mkdir()
        try:
            run_git(["checkout-index", "-a", "-q", f"--prefix={copy}/"], worktree)
            run_git(["checkout-index", "-q", "--stage=2", f"--prefix={copy}/", "--", *paths], worktree)
            for path, content in resolved.items():
                target = copy / path
                if not target.parent.resolve().is_relative_to(copy.resolve()):
                    raise GitError(f"{path} is not inside the merged tree")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content.encode("utf-8"))
        except (GitError, OSError):
            shutil.rmtree(copy, ignore_errors=True)
            raise
        return copy

    # -- the run ----------------------------------------------------------

    def _run(self, command: str, copy: Path, box: Dict[str, Any], limit: float) -> Dict[str, Any]:
        refused = command_policy.refusal(command)
        if refused:
            raise _Refused(f"`{command}` was not run: {refused}")
        if self._left < 1:
            raise _Refused("no time was left to regenerate it: the request's limit for lock files was used up")
        started = time.monotonic()
        try:
            return sandbox.run_sandboxed(command, str(copy), box, max(1, int(min(limit, self._left))))
        except sandbox.SandboxUnavailable as exc:
            raise _Refused(f"sandbox unavailable: {exc}") from exc
        except OSError as exc:
            raise _Refused(f"sandbox unavailable: {exc.strerror or exc}") from exc
        finally:
            self._left -= time.monotonic() - started

    def _image(self, copy: Path, box: Dict[str, Any]) -> None:
        """The project's image built within the budget, when the box asks for it."""
        applied = sandbox.normalize(box)
        if applied["mode"] != "container" or not applied["stack_image"]:
            return
        started = time.monotonic()
        try:
            built = stack_image.ensure(sandbox.container_runtime(), str(copy), int(max(1, self._left)))
        except sandbox.SandboxUnavailable as exc:
            raise _Refused(f"sandbox unavailable: {exc}") from exc
        finally:
            self._left -= time.monotonic() - started
        if not built.get("image"):
            raise _Refused(f"sandbox unavailable: {built.get('error')}")

    def _one(self, note: Dict[str, Any], copy: Path, before: Dict[str, str]) -> bytes:
        """The regenerated lock file of *note*; ``_Refused`` when it is a person's."""
        path = note["path"]
        tool = lock_files.TOOLS[Path(path).name]
        manifest = lock_files.manifest_of(path)
        for needed in (manifest, path):
            if not _is_file(before, needed):
                raise _Refused(f"the merged tree has no {needed}")
        box = self._box()
        # The version first, with the network off: which command, and whether the tool is there.
        probe = self._run(f"{tool.name} --version", copy, {**box, "network": False}, VERSION_SECONDS)
        if probe.get("exit_code") != 0:
            raise _Refused(f"{tool.name} is not in the sandbox (`{tool.name} --version` "
                           f"{_ended(probe)})")
        version = lock_files.version_in(str(probe.get("stdout") or ""))
        command = lock_files.in_folder(path, tool.command(version))
        lock = copy / path
        observed: Dict[str, Any] = {"command": command, "tool_version": version,
                                    "sha256_before": _sha(lock.read_bytes()), "sha256_after": None}
        note["observed"] = observed
        run = self._run(command, copy, box, self._left)
        output = f"{run.get('stdout') or ''}{run.get('stderr') or ''}"
        applied = run.get("sandbox") or {}
        observed.update(exit_code=run.get("exit_code"), timed_out=bool(run.get("timed_out")),
                        output_tail=output[-OUTPUT_TAIL_CHARS:],
                        sandbox={k: applied[k] for k in _SANDBOX_KEYS if k in applied})
        after = _tree(copy)
        others = sorted(p for p in before.keys() | after.keys() if p != path and before.get(p) != after.get(p))
        observed["other_files_changed"] = others[:SHOWN_FILES]
        if _is_file(after, path) and lock.stat().st_size <= MAX_LOCK_BYTES:
            content = lock.read_bytes()
            observed["sha256_after"] = _sha(content)
        if run.get("exit_code") != 0:
            network = "" if box.get("network") else " with the network off"
            raise _Refused(f"`{command}` {_ended(run)}{network}")
        if others:
            raise _Refused(f"`{command}` changed more than the lock file: {', '.join(others[:SHOWN_FILES])}")
        if observed["sha256_after"] is None:
            raise _Refused("the lock file is not a regular file of at most "
                           f"{MAX_LOCK_BYTES // 1_000_000} MB after `{command}`")
        wrong = lock_files.problem(path, (copy / manifest).read_bytes(), content)
        if wrong:
            raise _Refused(f"the regenerated lock file was refused: {wrong}")
        return content

    def regenerate(self, worktree: Path, resolved: Dict[str, str]) -> Optional[Dict[str, bytes]]:
        """Each noted lock file's new bytes, or ``None`` when one is a person's.

        Called once every other conflicted file is in *resolved* and passed its
        checks. Nothing is written in *worktree*."""
        if not self.notes:
            return {}
        paths = [note["path"] for note in self.notes]
        if any(note["state"] != "waiting" for note in self.notes):
            return None
        try:
            copy = self._copy(worktree, paths, resolved)
        except (GitError, OSError) as exc:
            for note in self.notes:
                note.update(state="person", reason=f"the merged tree could not be copied: {exc}"[:500])
            return None
        contents: Dict[str, bytes] = {}
        try:
            before = _tree(copy)
            for note in self.notes:
                try:
                    self._image(copy, self._box())
                    contents[note["path"]] = self._one(note, copy, before)
                except (_Refused, OSError) as exc:
                    note.update(state="person", reason=str(exc)[:1000])
                    self._failed[self._merge] = self.notes
                    return None
                before[note["path"]] = _tree(copy)[note["path"]]
                note.update(state="regenerated", reason=None)
        finally:
            shutil.rmtree(copy, ignore_errors=True)
        return contents

    def problems(self) -> List[str]:
        """What stopped the merge here, one line per lock file left to a person."""
        return [f"{note['path']}: {note['reason']}" for note in self.notes if note["state"] == "person"]


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _ended(run: Dict[str, Any]) -> str:
    if run.get("timed_out"):
        return f"was stopped after {run.get('timeout_seconds')} s"
    said = f"{run.get('stderr') or ''}".strip() or f"{run.get('stdout') or ''}".strip()
    return f"exited {run.get('exit_code')}{': ' + said[-400:] if said else ''}"
