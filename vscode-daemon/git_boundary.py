"""Host git never takes its git dir or its configuration from a file sandboxed code can write.

A sandboxed command has its folder mounted read-write, and the daemon runs git
on the host in that same folder before and after. Git finds its repository,
and with it the configuration that names programs to run, from the ``.git`` it
meets there. This module holds both sides of that boundary, and every git the
daemon runs is built here (``argv``, ``run_on``; ``tests/test_git_boundary.py``
checks that no other module builds one).

**On the host** (``argv``):

- in a worktree La Fabrique made (``<common>/fabrique-worktrees/<name>``) the
  git dir is the one git recorded under ``<common>/worktrees/`` when the
  worktree was made (``admin_dir``), named with ``--git-dir`` and
  ``--work-tree``; the worktree's own ``.git`` is never read;
- anywhere else the repository is the person's own, found as git finds it
  (its ownership check included), except that a ``.git`` that appeared while a
  sandboxed command had the folder is never used, and neither is a folder that
  itself looks like a bare repository;
- ``SAFE_CONFIG`` always: no fsmonitor, no hooks, nothing run in a submodule or
  a nested repository. The person's own hooks still run on a push and on a
  merge in their checkout, unless they live in the working tree;
- a command that shows content runs no external diff and no textconv.

**In the sandbox** (``during``, ``mount_paths``): the folder's ``.git`` (the
pointer file of a worktree, or a real repository's folder) and any file of the
working tree the repository's configuration includes are mounted read-only
over themselves. The whole ``.git`` folder, not only ``config`` and ``hooks``:
git also reads files that may not exist yet (``commondir``,
``config.worktree``), which cannot be mounted. A command that commits in the
project's own repository from inside the sandbox therefore fails; reading its
state works, and a repository a test makes for itself elsewhere is writable. A
console producer's private repository (``console_run``) stays writable, since
no host git ever uses it.

After the run a worktree's pointer is checked and written back when it is not
git's; a ``.git`` that was not there before is renamed aside, never deleted.
Where the file system ignores case, a read-only mount covers one spelling of
the name only, so the repository's metadata is also compared with what it was,
and host git refuses the folder when it changed.

``SAFE_CONFIG`` and the explicit git dir come from ``console_run`` (after Aixle
Flow, Apache 2.0). The rule that a sandbox may write the workspace but not its
``.git`` is OpenAI Codex CLI's (Apache 2.0), whose workspace-write sandbox
keeps ``.git`` read-only; no code was copied.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
import subprocess
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

logger = logging.getLogger("fabrique-daemon.git")

WORKTREES_DIR = "fabrique-worktrees"
RUN_TIMEOUT_SECONDS = 60
# Every host git: nothing the working tree, a hook or a nested repository holds runs.
_NO_HOOKS = ("-c", "core.hooksPath=/dev/null")
_SAFE = (
    "-c", "core.fsmonitor=false",
    "-c", "submodule.recurse=false", "-c", "core.untrackedCache=false",
    "-c", "fetch.recurseSubmodules=false", "-c", "push.recurseSubmodules=no",
    "-c", "diff.ignoreSubmodules=dirty", "-c", "diff.submodule=short", "-c", "status.submoduleSummary=false",
)
SAFE_CONFIG = (*_SAFE, *_NO_HOOKS)
# ``dirty``: a submodule's recorded commit is still compared, its work tree is never entered.
_NO_DRIVERS = ("--no-ext-diff", "--no-textconv")
_VERB_FLAGS = {
    "diff": (*_NO_DRIVERS, "--ignore-submodules=dirty"),
    "show": _NO_DRIVERS,
    "log": _NO_DRIVERS,
    "blame": ("--no-textconv",),
    "status": ("--ignore-submodules=dirty",),
}
# The person's own hooks run only on these, and only in the person's checkout.
_HOOKED_VERBS = frozenset({"push", "merge"})
# What selects a repository in the environment: never inherited from the daemon's own.
REPOSITORY_ENV = frozenset({
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX", "GIT_NAMESPACE",
})
# Where a hook, an alias or a hooks path could be planted in the repository.
GUARDED = ("config", "config.worktree", "commondir", "hooks", "info")


class GitError(Exception):
    """A git command that failed, with git's own words."""


# --- La Fabrique's own record of a worktree -------------------------------


def _is_git_dir(folder: Path) -> bool:
    return (folder / "HEAD").is_file() and (folder / "objects").is_dir()


def _check_common(admin: Path, common: Path) -> None:
    """``GitError`` when *admin* names another repository's configuration than *common*'s."""
    try:
        named = (admin / "commondir").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return
    if os.path.realpath(admin / named) != os.path.realpath(common):
        raise GitError(f"the git dir of {admin.name} names another repository")


def admin_dir(worktree: Path) -> Path:
    """A La Fabrique worktree's own git dir, found from the common dir (never from ``.git``).

    A task worktree is ``<common>/fabrique-worktrees/<name>`` and git records
    it in ``<common>/worktrees/<id>/gitdir``: both outside what a sandbox
    mounts."""
    if worktree.parent.name != WORKTREES_DIR:
        raise GitError("not a task worktree La Fabrique made")
    common = worktree.parent.parent
    real = worktree.resolve()
    admins = common / "worktrees"
    listed = sorted(admins.iterdir()) if admins.is_dir() else []
    # git names it after the folder, with a number only when that was taken.
    for admin in sorted(listed, key=lambda a: a.name != worktree.name):
        try:
            recorded = Path((admin / "gitdir").read_text(encoding="utf-8").strip())
        except (OSError, UnicodeDecodeError):
            continue
        if recorded.name == ".git" and recorded.parent.resolve() == real:
            _check_common(admin, common)
            return admin
    raise GitError("not a task worktree La Fabrique made")


def pointer_problem(worktree: Path, admin: Path) -> Optional[str]:
    """Why the worktree's ``.git`` is not git's pointer to *admin*, else ``None``."""
    dotgit = worktree / ".git"
    try:
        if not stat.S_ISREG(os.lstat(dotgit).st_mode):
            return "the worktree's .git is no longer the file La Fabrique wrote"
        text = dotgit.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return "the worktree's .git cannot be read"
    lines = text.splitlines()
    if len(lines) != 1 or not lines[0].startswith("gitdir: "):
        return "the worktree's .git was rewritten"
    named = Path(lines[0][len("gitdir: "):])
    named = named if named.is_absolute() else worktree / named
    if os.path.realpath(named) != os.path.realpath(admin):
        return "the worktree's .git points at another git dir"
    return None


def restore_pointer(worktree: Path, admin: Path) -> None:
    """The worktree's ``.git`` written back as git writes it: plain file operations, no git.

    A folder there (a console producer's private repository) is removed
    without following a symlink; a symlink is removed, never its target."""
    dotgit = worktree / ".git"
    if dotgit.is_dir() and not dotgit.is_symlink():
        shutil.rmtree(dotgit)
    elif os.path.lexists(dotgit):
        dotgit.unlink()
    dotgit.write_text(f"gitdir: {admin}\n", encoding="utf-8")


def repair_pointer(worktree: Path) -> Optional[str]:
    """Put a La Fabrique worktree's ``.git`` back to git's own pointer before
    any git runs there (a console producer's private repository left by a run
    never collected, or a rewritten pointer): why it was needed, else ``None``."""
    try:
        admin = admin_dir(worktree)
    except (OSError, GitError):
        return None
    problem = pointer_problem(worktree, admin)
    if problem:
        restore_pointer(worktree, admin)
    return problem


def _ours(folder: Path) -> Optional[Path]:
    """The La Fabrique worktree *folder* is or lies in, by its path alone."""
    for here in (folder, *folder.parents):
        if here.parent.name == WORKTREES_DIR and _is_git_dir(here.parent.parent):
            return here
    return None


def recorded_git_dir(folder: Path) -> Optional[Path]:
    """The git dir of the La Fabrique worktree *folder* is or lies in, from
    git's record; ``None`` when it is in none."""
    ours = _ours(Path(os.path.realpath(folder)))
    try:
        return admin_dir(ours) if ours is not None else None
    except (OSError, GitError):
        return None


def tree_digest(base: Path) -> str:
    """The sha256 of every file under the guarded parts of *base* (names and bytes)."""
    digest = hashlib.sha256()
    for name in GUARDED:
        top = base / name
        if top.is_dir():
            paths = sorted(p for p in top.rglob("*") if p.is_file())
        else:
            paths = [top] if top.is_file() else []
        for path in paths:
            digest.update(str(path.relative_to(base)).encode() + b"\0")
            try:
                digest.update(path.read_bytes())
            except OSError:
                digest.update(b"<unreadable>")
    return digest.hexdigest()


# --- A sandboxed command in a folder --------------------------------------


@dataclass
class _Run:
    """A folder as it was before a sandboxed command got it."""

    folder: Path
    admin: Optional[Path] = None  # La Fabrique's worktree with git's pointer in it.
    absent: bool = False  # It had no ``.git``.
    link: Optional[str] = None  # Its ``.git`` was this symlink: no mount protects one.
    git_dir: Optional[Path] = None  # Where that symlink led.
    digest: Optional[str] = None  # Its metadata, where a mount alone is not enough.
    included: Dict[Path, Optional[bytes]] = field(default_factory=dict)
    count: int = 0

    @property
    def dotgit(self) -> Path:
        return self.folder / ".git"

    def read_only(self) -> List[Path]:
        """What the sandbox mounts read-only over itself."""
        paths = [] if self.absent or self.link is not None else [self.dotgit]
        if _ours(self.folder) == self.folder and self.admin is None:
            paths = []  # A console producer's private repository.
        return [*paths, *(p for p, data in self.included.items() if data is not None)]

    def changed(self) -> Optional[str]:
        """Why host git may not trust the folder's configuration now, else ``None``."""
        if self.digest is not None and _fingerprint(self.dotgit) != self.digest:
            return "the repository's metadata (.git: config, hooks or info)"
        for path, data in self.included.items():
            if _bytes(path) != data:
                return f"{path.relative_to(self.folder)}, which the repository's configuration includes,"
        return None


_LOCK = threading.RLock()
_RUNS: Dict[Path, _Run] = {}
# Folders whose metadata changed during a run and could not be put back: why.
_REFUSED: Dict[Path, str] = {}


def _bytes(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _fingerprint(dotgit: Path) -> str:
    if dotgit.is_dir():
        return tree_digest(dotgit)
    return hashlib.sha256(_bytes(dotgit) or b"").hexdigest()


def _ignores_case(folder: Path) -> bool:
    """Whether another spelling of ``.git`` opens the same file (macOS, Windows)."""
    try:
        return os.path.samefile(folder / ".git", folder / ".GIT")
    except OSError:
        return False


def _included_files(folder: Path) -> Dict[Path, Optional[bytes]]:
    """The files of the working tree *folder* that git's configuration comes
    from (an ``include.path`` into the tree), with their bytes; ``None`` for
    one that is named and does not exist. Read before the command starts."""
    try:
        # From the top of the checkout: git writes a relative origin against it.
        top = _locate(folder)[1] or folder
        listed = subprocess.run(  # noqa: S603 - fixed argv, no shell.
            argv(["config", "--list", "--show-origin", "-z"], top), cwd=str(top),
            capture_output=True, timeout=RUN_TIMEOUT_SECONDS, check=False,
            env={k: v for k, v in os.environ.items() if k not in REPOSITORY_ENV},
        )
    except (OSError, subprocess.SubprocessError, GitError):
        return {}
    fields = listed.stdout.decode("utf-8", "surrogateescape").split("\0")
    found: Dict[Path, Optional[bytes]] = {}
    for origin, entry in zip(fields[0::2], fields[1::2]):
        if not origin.startswith("file:"):
            continue
        source = Path(os.path.normpath(top / origin[len("file:"):]))
        named = [source]
        key, _, value = entry.partition("\n")
        if key.startswith(("include.", "includeif.")) and key.endswith(".path"):
            named.append(Path(os.path.normpath(source.parent / os.path.expanduser(value))))
        for path in named:
            real = Path(os.path.realpath(path))
            if real.is_relative_to(folder) and not real.is_relative_to(folder / ".git"):
                found[real] = _bytes(real)
    return found


def _before(folder: Path) -> _Run:
    """*folder* as it is, a La Fabrique worktree's pointer put right first."""
    run = _Run(folder)
    if _ours(folder) == folder:
        if not run.dotgit.is_dir() or run.dotgit.is_symlink():
            repair_pointer(folder)
            try:
                run.admin = admin_dir(folder)
            except (OSError, GitError):
                run.admin = None
        return run
    if not os.path.lexists(run.dotgit):
        run.absent = True
    elif run.dotgit.is_symlink():
        run.link, run.git_dir = os.readlink(run.dotgit), Path(os.path.realpath(run.dotgit))
    elif _ignores_case(folder):
        run.digest = _fingerprint(run.dotgit)
    run.included = _included_files(folder)
    return run


def _aside(path: Path) -> str:
    """*path* renamed beside itself: the person may want what is in it."""
    kept = path.with_name(f"{path.name}.sandbox-{uuid.uuid4().hex[:8]}")
    os.rename(path, kept)
    return kept.name


def _settle(run: _Run) -> List[str]:
    """After a command: what it left where host git would look, put right. What was done."""
    notes: List[str] = []
    try:
        if run.admin is not None:
            problem = pointer_problem(run.folder, run.admin)
            if problem:
                restore_pointer(run.folder, run.admin)
                notes.append(f"{problem}; it was written back")
        elif run.absent and os.path.lexists(run.dotgit):
            notes.append(f"a .git that was not there before the run was renamed {_aside(run.dotgit)}")
        elif run.link is not None and not (run.dotgit.is_symlink() and os.readlink(run.dotgit) == run.link):
            if os.path.lexists(run.dotgit):
                notes.append(f".git was replaced; what replaced it was renamed {_aside(run.dotgit)}")
            os.symlink(run.link, run.dotgit)
        for path, data in run.included.items():
            if _bytes(path) == data:
                continue
            if os.path.lexists(path):
                notes.append(f"{path.name}, which the repository's configuration includes, changed; "
                             f"the new one was renamed {_aside(path)}")
            if data is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
    except OSError as exc:
        _REFUSED[run.folder] = f"what a sandboxed command left could not be put right ({exc.strerror or exc})"
    why = run.changed()
    if why:
        _REFUSED[run.folder] = f"{why} changed while a sandboxed command had the folder"
    if run.folder in _REFUSED:
        notes.append(f"{_REFUSED[run.folder]}; host git is refused there")
    return notes


@contextmanager
def during(cwd: str) -> Iterator[List[str]]:
    """A sandboxed command's time in *cwd*: from before its mounts are named
    until it has ended. The list yielded holds, afterwards, what had to be put
    right (for the run's report)."""
    folder = Path(os.path.realpath(cwd))
    notes: List[str] = []
    with _LOCK:
        run = _RUNS.get(folder)
        if run is None:
            run = _RUNS[folder] = _before(folder)
        run.count += 1
    try:
        yield notes
    finally:
        with _LOCK:
            try:
                notes += _settle(run)
            finally:
                run.count -= 1
                if not run.count:
                    _RUNS.pop(folder, None)
        for note in notes:
            logger.warning("After a sandboxed command in %s: %s", folder, note)


def mount_paths(cwd: str) -> List[tuple[str, str]]:
    """``(host path, path under the folder)`` of what a sandbox given *cwd*
    read-write mounts read-only over itself."""
    folder = Path(os.path.realpath(cwd))
    with _LOCK:
        run = _RUNS.get(folder) or _before(folder)
    return [(str(path), path.relative_to(folder).as_posix()) for path in run.read_only()]


def read_dirs(cwd: str) -> Optional[tuple[str, str]]:
    """``(git dir, common dir)`` a worktree's ``.git`` file names, for the
    sandbox to read them; ``None`` when it is not one, or names what is not
    its own repository's."""
    folder = Path(os.path.realpath(cwd))
    marker = folder / ".git"
    try:
        if not stat.S_ISREG(os.lstat(marker).st_mode):
            return None
        with open(marker, encoding="utf-8") as handle:
            line = handle.readline().strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not line.startswith("gitdir:"):
        return None
    git_dir = os.path.normpath(os.path.join(folder, line[len("gitdir:"):].strip()))
    if _ours(folder) == folder:
        common = folder.parent.parent
        try:
            return str(admin_dir(folder)), str(common)
        except (OSError, GitError):
            # No record: only a git dir of this very repository.
            own = os.path.realpath(os.path.dirname(git_dir)) == os.path.realpath(common / "worktrees")
            return (git_dir, str(common)) if own else None
    common_dir = git_dir
    try:
        with open(os.path.join(git_dir, "commondir"), encoding="utf-8") as handle:
            common_dir = os.path.normpath(os.path.join(git_dir, handle.readline().strip()))
    except (OSError, UnicodeDecodeError):
        pass
    if not os.path.isdir(common_dir) or Path(common_dir).is_relative_to(folder):
        return None
    return git_dir, common_dir


# --- Git on the host ------------------------------------------------------


def _refuse_changed(folder: Path) -> None:
    """``GitError`` while the repository at *folder* cannot be trusted (``_Run.changed``)."""
    with _LOCK:
        for tainted, why in _REFUSED.items():
            if folder.is_relative_to(tainted):
                raise GitError(f"no git is run in {tainted}: {why}; check it by hand, then restart the daemon")
        for running, run in _RUNS.items():
            if folder.is_relative_to(running) and (why := run.changed()):
                raise GitError(f"no git is run in {running}: {why} changed while a sandboxed command has the folder")


def _locate(cwd: Path) -> tuple[List[str], Optional[Path]]:
    """``(what names the repository, the person's checkout)`` for a git in *cwd*;
    no checkout for a La Fabrique worktree."""
    here = Path(os.path.realpath(cwd))
    ours = _ours(here)
    if ours is not None:
        _refuse_changed(ours)
        try:
            admin = admin_dir(ours)
        except (OSError, GitError):
            # Removed or never git's: git says so itself, never from the folder's .git.
            admin = ours.parent.parent / "worktrees" / ".unrecorded"
        return [f"--git-dir={admin}", f"--work-tree={ours}"], None
    skipped = False
    for folder in (here, *here.parents):
        with _LOCK:
            run = _RUNS.get(folder)
        if run is not None and run.absent:
            skipped = True  # Whatever is there now was not when the command started.
        elif os.path.lexists(folder / ".git"):
            _refuse_changed(folder)
            if run is not None and run.git_dir is not None:
                return [f"--git-dir={run.git_dir}", f"--work-tree={folder}"], folder
            return ([f"--git-dir={folder / '.git'}", f"--work-tree={folder}"] if skipped else []), folder
        elif _is_git_dir(folder) and (folder / "refs").is_dir():
            skipped = True  # A bare repository is never taken from where the command runs.
    return ([f"--git-dir={here / '.git'} (not trusted)"] if skipped else []), None


def _hooks_in_tree(checkout: Path, prefix: Sequence[str], env: Dict[str, str]) -> bool:
    """Whether the hooks *checkout* would run live in its working tree, where
    a delivery or a sandboxed command may write them."""
    try:
        found = subprocess.run(  # noqa: S603 - fixed argv, no shell.
            ["git", *prefix, *_SAFE, "rev-parse", "--git-path", "hooks"], cwd=str(checkout),
            env=env, capture_output=True, text=True, timeout=RUN_TIMEOUT_SECONDS, check=False,
        )
        if found.returncode != 0 or not found.stdout.strip():
            return True
        hooks = checkout / found.stdout.strip()
        places = [hooks, *(hooks.iterdir() if hooks.is_dir() else [])]
    except (OSError, subprocess.SubprocessError):
        return True
    real = [Path(os.path.realpath(p)) for p in places]
    return any(p.is_relative_to(checkout) and not p.is_relative_to(checkout / ".git") for p in real)


def _verb_at(args: Sequence[str]) -> int:
    at = 0
    while at < len(args) and args[at] == "-c":
        at += 2
    return at


def argv(args: Sequence[str], cwd: Path) -> List[str]:
    """The argument list of ``git <args>`` on the host in *cwd* (module docstring)."""
    prefix, checkout = _locate(Path(cwd))
    at = _verb_at(args)
    verb = args[at] if at < len(args) else ""
    config: Sequence[str] = SAFE_CONFIG
    if checkout is not None and verb in _HOOKED_VERBS:
        env = {k: v for k, v in os.environ.items() if k not in REPOSITORY_ENV}
        config = SAFE_CONFIG if _hooks_in_tree(checkout, prefix, env) else _SAFE
    return ["git", *prefix, *config, *args[:at + 1], *_VERB_FLAGS.get(verb, ()), *args[at + 1:]]


def run_on(prefix: Sequence[str], cwd: Path, args: Sequence[str], check: bool = True) -> subprocess.CompletedProcess:
    """``git`` on a repository the caller names in *prefix*, with ``SAFE_CONFIG``
    and none of the environment's ``GIT_*``: for a worktree a console producer
    had, or a private repository before it gets one."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell.
            ["git", *prefix, *SAFE_CONFIG, *args],
            cwd=str(cwd), env=env, capture_output=True, text=True,
            timeout=RUN_TIMEOUT_SECONDS, check=False,
        )
    except FileNotFoundError as e:
        raise GitError("git is not installed on this machine") from e
    except subprocess.TimeoutExpired as e:
        raise GitError(f"git {args[0]} took too long") from e
    if check and result.returncode != 0:
        raise GitError((result.stderr or result.stdout).strip() or f"git {args[0]} failed")
    return result
