"""``workspace.git.resolve``: a merge conflict resolved and verified, all or nothing (issue #781).

Two merges are resolved here, with the same checks: a task branch merged
into the sprint branch (the integration), and a done task's branch merged
into another task's own branch to bring it up to date before it delivers
(``update_from``, ``git_overlap``; point 1). Never a rebase.

The sprint integration (``sprint_integration.integrate``) reports each task
branch git cannot merge on its own, and its deterministic resolvers cannot
(``git_auto_resolve``), with the conflicted files. This applies a proposed resolution to that same merge and commits it only
when what the platform observes holds; the resolver's "resolved" is a claim.

Per request: the sprint branch (``fabrique/sprint-<id>``, in the worktree La
Fabrique made for it), the task branch to merge, and the resolution: the
whole text of every conflicted file. The merge is started again
(``--no-commit``), the files written, and checked:

- every conflicted file is resolved, and only those are written (a file git
  merged on its own stays byte-identical to git's merge);
- no conflict marker is left (``<<<<<<<``, ``=======``, ``>>>>>>>``, ``|||||||``
  at the start of a line);
- each file that has a parser here parses (``.json``, ``.py``);
- **both sides kept**: every line either branch added relative to the merge
  base is still in the file, counted as a multiset (in JSON a trailing comma
  is not compared: it is syntax, and the file must parse; sprint 5: a
  ``git checkout --ours`` took one side's whole file and silently dropped a
  hunk of the other's that had merged cleanly).

Only when every check passes is the merge committed, as La Fabrique, with a
message naming the resolver. Otherwise it is aborted and nothing is written
to the branch, not even the files that passed (CodeRabbit's all-or-nothing):
the reply lists what failed, per file, for the backend to send back or hold
for a person. A resolution may name a line it drops, with a reason (``drops``, a claim):
when every lost line was named and every other check holds, nothing is
committed either; the reply says ``held`` and the resolution waits for a
person (dropping either side's work is a person's decision). A lost line it
did not name is a failure.

Two more observations (``git_resolve_checks``): outside the conflict regions
the file is git's merge byte for byte, also for a whole-file ``content``; and
no test either side holds is lost, unless a side deleted it.

A person may accept a held resolution (``accept``: who, and the lines the
daemon showed dropped, per file). The same request is checked again from the
start and committed only when every check holds and the lines it drops are
exactly those accepted; the commit names the person (``Fabrique-Accepted-By``).
With ``accept.edited`` the person edited the proposal first: the regions are
the person's text, checked the same way, and the commit also carries
``Fabrique-Edited-By``. A merge a person accepted is never recorded for rerere.

A committed resolution is recorded with ``git rerere`` (``git_rerere``), so
the same conflict met again (the next integration, a task brought up to date
by merge) is replayed by ``git_auto_resolve`` and checked again there.

A conflicted dependency lock file is never taken from a resolution: once the
other files pass, its package manager writes it again (``lock_regen``, the
request's ``lock_files``, issue #1014), or nothing is committed and
``problems`` says why. Its stages are never sent (``lock_file``).

``conflict_stages`` gives the base, ours and theirs of each conflicted file
(git's index stages 1, 2 and 3) and its conflict ``regions`` (diff3 style,
with a few lines around each): the input a resolver needs. A resolution
names, per file, either its whole ``content`` or the text of each region in
order (``regions``); the rest of the file is then git's merge, byte for byte.
"""

import ast
import asyncio
import json
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

import git_rerere
import line_endings
import lock_files
import lock_regen
import merge_mark
import project_lock
from git_resolve_checks import (acceptance_differs, match_drops, missing_tests, outside_regions, valid_acceptance,
                                valid_drops)
from git_workspace import COMMITTER, WORKTREES_DIR, GitError, _out, admin_dir, run_git, valid_branch

_SPRINT_BRANCH = re.compile(r"^fabrique/sprint-\d{1,12}$")
# A task's own branch, brought up to date with a done task's branch (``update_from``, point 1).
_TASK_BRANCH = re.compile(r"^fabrique/task-\d{1,12}$")
# A marker line, also with CRLF endings (git writes CRLF markers in a CRLF file).
_MARKER = re.compile(r"^(<{7}|={7}|>{7}|\|{7})( |\r?$)", re.MULTILINE)
MAX_FILES = 50
MAX_FILE_BYTES = 1_000_000
MAX_STAGE_CHARS = 60_000
# What one conflict report carries of the stages, all files together.
MAX_STAGES_TOTAL = 200_000
SHOWN_LINES = 20


def _worktree(workspace_root: str, branch: str) -> Path:
    if not (_SPRINT_BRANCH.match(branch) or _TASK_BRANCH.match(branch)):
        raise GitError(f"not a sprint or task branch La Fabrique made: {branch!r}")
    folder = Path(workspace_root).expanduser()
    if not folder.is_dir():
        raise GitError(f"no such folder: {workspace_root}")
    common = Path(_out(["rev-parse", "--git-common-dir"], folder))
    common = common if common.is_absolute() else (folder / common).resolve()
    path = common / WORKTREES_DIR / branch.replace("/", "__")
    if not (path / ".git").exists():
        raise GitError(f"La Fabrique's worktree is not here: {branch}")
    admin_dir(path)  # Raises unless git recorded it as La Fabrique's worktree.
    if _out(["rev-parse", "--abbrev-ref", "HEAD"], path) != branch:
        raise GitError(f"the worktree does not have {branch} checked out")
    return path


def _inside(requested: Any) -> Optional[str]:
    if not isinstance(requested, str) or not requested or "\\" in requested:
        return None
    pure = PurePosixPath(requested)
    if pure.is_absolute() or ".." in pure.parts or pure.parts[:1] == (".git",):
        return None
    return pure.as_posix()


def _stage(worktree: Path, number: int, path: str) -> Optional[str]:
    """The file at index stage *number* (1 base, 2 ours, 3 theirs), or ``None``."""
    result = run_git(["show", f":{number}:{path}"], worktree, check=False)
    return result.stdout if result.returncode == 0 else None


# One conflict region in diff3 style: ours, the merge base, theirs (LF or CRLF lines).
_REGION = re.compile(
    r"^<{7}[^\n]*\n(?P<ours>.*?)^\|{7}[^\n]*\n(?P<base>.*?)^={7}\r?\n(?P<theirs>.*?)^>{7}[^\n]*(?:\n|\Z)",
    re.S | re.M,
)
_MARKER_LINE = re.compile(r"^(<{7}|\|{7}|={7}|>{7})[^\n]*\n?", re.M)
CONTEXT_LINES = 3
MAX_REGIONS = 40


def _diff3(worktree: Path, path: str) -> Optional[str]:
    """The conflicted file with diff3 markers (``ours``, base, ``theirs``), or ``None``.

    Read as bytes, so its line endings (CRLF included) stay as git wrote them.
    """
    if run_git(["checkout", "--conflict=diff3", "--", path], worktree, check=False).returncode != 0:
        return None
    try:
        return (worktree / path).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def newline_of(text: str) -> str:
    """``\r\n`` when most of *text*'s lines (marker lines left out) end so, else ``\n``."""
    return line_endings.newline_of(_MARKER_LINE.sub("", text))  # The edit tool's rule too.


def write_exact(path: Path, content: str) -> None:
    """*content* written as it is: no newline translated, on any platform."""
    path.write_bytes(content.encode("utf-8"))


def regions_of(text: str) -> List[Dict[str, str]]:
    """Each conflict region of a diff3-marked *text*, with a few lines around it."""
    out = []
    for m in _REGION.finditer(text):
        before = text[: m.start()].splitlines()[-CONTEXT_LINES:]
        after = text[m.end():].splitlines()[:CONTEXT_LINES]
        out.append({"ours": m.group("ours"), "base": m.group("base"), "theirs": m.group("theirs"),
                    "before": "\n".join(before), "after": "\n".join(after)})
    return out


def apply_regions(text: str, replacements: List[str]) -> Optional[str]:
    """*text* with its i-th conflict region replaced by ``replacements[i]``; ``None`` on a count mismatch."""
    found = list(_REGION.finditer(text))
    if len(found) != len(replacements) or not all(isinstance(r, str) for r in replacements):
        return None
    newline = newline_of(text)
    parts, last = [], 0
    for m, new in zip(found, replacements):
        if newline == "\r\n":  # A region of a CRLF file keeps the file's line endings.
            new = re.sub(r"(?<!\r)\n", "\r\n", new)
        parts += [text[last:m.start()], new if not new or new.endswith("\n") else new + newline]
        last = m.end()
    return "".join(parts) + text[last:]


def conflict_stages(worktree: Path, files: List[str]) -> List[Dict[str, Any]]:
    """Base, ours and theirs of each conflicted file, each cut to
    ``MAX_STAGE_CHARS`` and all of them to ``MAX_STAGES_TOTAL``; a file past
    the total is listed with ``left_out``."""
    out = []
    used = 0
    for path in files[:MAX_FILES]:
        if lock_files.is_lock_file(path):  # Its text goes to nobody: it is regenerated (``lock_regen``).
            out.append({"path": path, "lock_file": True})
            continue
        entry: Dict[str, Any] = {"path": path, "truncated": False}
        for number, name in ((1, "base"), (2, "ours"), (3, "theirs")):
            text = _stage(worktree, number, path)
            if text is not None and len(text) > MAX_STAGE_CHARS:
                text, entry["truncated"] = text[:MAX_STAGE_CHARS], True
            entry[name] = text
        marked = _diff3(worktree, path)
        # The regions a resolver answers one by one (``regions`` in a resolution).
        entry["regions"] = regions_of(marked)[:MAX_REGIONS] if marked else None
        size = sum(len(entry[n] or "") for n in ("base", "ours", "theirs"))
        if used + size > MAX_STAGES_TOTAL:
            entry = {"path": path, "left_out": True}
        else:
            used += size
        out.append(entry)
    return out


def _same_line(path: str):
    """How two lines compare: in JSON a trailing comma is syntax, not a side's work."""
    if path.endswith(".json"):
        return lambda line: line.rstrip().rstrip(",")
    return lambda line: line


def added_lines(base: str, side: str, path: str = "") -> Counter:
    """The lines *side* added relative to *base* (blank lines left out), as a multiset."""
    old, new = base.splitlines(), side.splitlines()
    key = _same_line(path)
    added: Counter = Counter()
    for tag, _i1, _i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            added.update(key(line) for line in new[j1:j2] if line.strip())
    return added


def lost_lines(base: str, ours: str, theirs: str, resolved: str, path: str = "") -> Dict[str, List[str]]:
    """Per side, the lines it added that *resolved* no longer has."""
    key = _same_line(path)
    have = Counter(key(line) for line in resolved.splitlines())
    lost: Dict[str, List[str]] = {}
    for name, side in (("ours", ours), ("theirs", theirs)):
        missing = added_lines(base, side, path) - have
        if missing:
            lost[name] = sorted(missing.elements())
    return lost


def parse_error(path: str, text: str) -> Optional[str]:
    """Why *text* does not parse as *path*'s language, or ``None`` (also when no parser applies)."""
    try:
        if path.endswith(".json"):
            json.loads(text)
        elif path.endswith(".py"):
            ast.parse(text)
    except (ValueError, SyntaxError) as e:
        return f"{type(e).__name__}: {e}"[:300]
    return None


def _check_file(worktree: Path, path: str, resolved: str, drops: Optional[List[Dict[str, str]]] = None,
                *, compare_outside: bool = True) -> Dict[str, Any]:
    """What the platform observes of *resolved*; *compare_outside* is off only for
    the daemon's own deterministic resolvers (``git_auto_resolve``)."""
    base, ours, theirs = (_stage(worktree, n, path) for n in (1, 2, 3))
    problems = []
    markers = len(_MARKER.findall(resolved))
    if markers:
        problems.append(f"{markers} conflict marker line(s) left")
    error = parse_error(path, resolved)
    if error:
        problems.append(f"does not parse: {error}")
    outside: Optional[bool] = None
    marked = _diff3(worktree, path) if compare_outside else None
    if compare_outside:
        outside = marked is not None and outside_regions(marked, resolved, _REGION) is not None
    if outside is False:
        problems.append("changes text git merged on its own, outside the conflict regions"
                        if marked is not None else "git's merge of this file could not be read to compare")
    lost = lost_lines(base or "", ours or "", theirs or "", resolved, path)
    named = match_drops(lost, drops or [], _same_line(path))
    for side, lines in named["undeclared"].items():
        shown = " | ".join(lines[:SHOWN_LINES])
        problems.append(f"drops {len(lines)} line(s) {side} added: {shown}")
    tests = missing_tests(path, base, ours, theirs, resolved)
    if tests and tests["unverifiable"]:
        # Fail closed: tests that cannot be counted are never reported kept.
        problems.append(f"the tests could not be counted: {tests['unverifiable']}")
    elif tests and tests["missing"]:
        shown = ", ".join(tests["missing"][:SHOWN_LINES])
        problems.append(f"removes {len(tests['missing'])} test(s) a side holds: {shown}")
    return {"path": path, "ok": not problems, "problems": problems, "lost": lost,
            "outside_unchanged": outside, "tests": tests, "dropped": named["dropped"],
            "named_not_lost": named["not_lost"], "held": not problems and bool(named["dropped"])}


def _abort(worktree: Path) -> None:
    run_git(["merge", "--abort"], worktree, check=False)


def resolve(workspace_root: str, branch: str, ref: str, files: list, resolver: str,
            accept: Any = None, locks: Any = None) -> Dict[str, Any]:
    """Merge *ref* into *branch* with *files* as the resolution; commit only when every check holds.

    *branch* is a sprint branch (the integration), or a task branch brought up
    to date with another task's branch (``update_from``); then *ref* must be a
    task branch too, and the task's worktree is held under the project's lock,
    as ``console_run.prepare`` holds it, so no delivery or edit writes there
    meanwhile.

    With *accept* (a person's acceptance of a held resolution), the lines it
    drops must be exactly the accepted ones, and then it is committed.
    *locks* is the request's ``lock_files`` (``lock_regen.Regenerator``).
    """
    worktree = _worktree(workspace_root, branch)
    if not valid_branch(ref):
        raise GitError(f"not a branch name: {ref!r}")
    if not _TASK_BRANCH.match(branch):
        return _resolve(worktree, branch, ref, files, resolver, accept, locks)
    if not _TASK_BRANCH.match(ref) or ref == branch:
        raise GitError(f"a task branch is brought up to date only with another task's branch: {ref!r}")
    with project_lock.lock_for(str(worktree)):
        return _resolve(worktree, branch, ref, files, resolver, accept, locks)


def _resolve(worktree: Path, branch: str, ref: str, files: list, resolver: str,
             accept: Any = None, locks: Any = None) -> Dict[str, Any]:
    with merge_mark.holding(worktree):
        if run_git(["status", "--porcelain"], worktree, check=False).stdout.strip():
            raise GitError("the worktree has uncommitted changes")
        tip = _out(["rev-parse", "--verify", f"{ref}^{{commit}}"], worktree)
        with merge_mark.merging(worktree, tip):
            return _resolve_marked(worktree, branch, ref, tip, files, resolver, accept, locks)


def _resolve_marked(worktree: Path, branch: str, ref: str, tip: str, files: list, resolver: str,
                    accept: Any, locks: Any) -> Dict[str, Any]:
    parent = _out(["rev-parse", "HEAD"], worktree)
    name, email = COMMITTER
    merge = run_git(
        ["-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
         "-c", "rerere.enabled=false", "merge", "--no-ff", "--no-commit", "--no-verify", tip],
        worktree, check=False,
    )
    conflicted = [f for f in _out(["diff", "--name-only", "--diff-filter=U"], worktree).splitlines() if f]
    report: Dict[str, Any] = {"branch": branch, "merged": ref, "source": tip, "parent": parent,
                              "conflicted": conflicted, "commit": None, "files": [], "problems": [], "held": False}
    if merge.returncode == 0 or not conflicted:
        _abort(worktree)
        report["problems"].append("no conflict to resolve: integrate merges this branch on its own")
        return report
    # Recorded now, so a resolution committed below is replayed for the same conflict elsewhere.
    git_rerere.preimage(worktree)
    waiting = [f for f in conflicted if lock_files.is_lock_file(f)]
    regenerator = lock_regen.Regenerator(locks)
    regenerable = regenerator.begin(worktree, waiting)
    if waiting:
        report["lock_files"] = regenerator.notes
    proposed: Dict[str, str] = {}
    drops: Dict[str, List[Dict[str, str]]] = {}
    for entry in files[:MAX_FILES] if isinstance(files, list) else []:
        path = _inside(entry.get("path")) if isinstance(entry, dict) else None
        content = entry.get("content") if isinstance(entry, dict) else None
        named = valid_drops(entry.get("drops")) if isinstance(entry, dict) else []
        if path in waiting:
            report["problems"].append(f"{path}: a lock file is regenerated, never taken from a resolution")
            continue
        if named is None:
            report["problems"].append(f"{path or entry.get('path')!r}: the named drops are malformed")
            continue
        if path in conflicted and content is None and isinstance(entry.get("regions"), list):
            # The text of each conflict region, in order: the rest is git's merge, unchanged.
            marked = _diff3(worktree, path)
            content = apply_regions(marked, entry["regions"]) if marked else None
            if content is None:
                report["problems"].append(f"{path}: the regions do not match the file's conflicts")
                continue
        if not path or not isinstance(content, str) or len(content.encode()) > MAX_FILE_BYTES:
            report["problems"].append(f"refused: {entry.get('path') if isinstance(entry, dict) else entry!r}")
            continue
        proposed[path] = content
        drops[path] = named
    extra = sorted(set(proposed) - set(conflicted))
    missing = sorted(set(conflicted) - set(proposed) - set(waiting))
    if extra:
        report["problems"].append(f"writes files git merged on its own: {', '.join(extra)}")
    if missing:
        report["problems"].append(f"leaves conflicted files unresolved: {', '.join(missing)}")
    if not regenerable:
        report["problems"] += regenerator.problems()
    for path in conflicted:
        if path in proposed:
            report["files"].append(_check_file(worktree, path, proposed[path], drops.get(path, [])))
    if report["problems"] or not all(f["ok"] for f in report["files"]):
        _abort(worktree)
        report["ok"] = False
        return report
    accepted = valid_acceptance(accept) if accept is not None else None
    if accept is not None:
        differs = acceptance_differs(report["files"], accepted["dropped"]) if accepted else []
        if accepted is None or differs:
            _abort(worktree)
            report["ok"], report["held"] = False, any(f["held"] for f in report["files"])
            report["problems"].append(
                "the acceptance is malformed" if accepted is None
                else f"the lines it drops now differ from those {accepted['by']} accepted: {', '.join(differs)}")
            return report
        report["accepted_by"] = accepted["by"]
    elif any(f["held"] for f in report["files"]):
        # Every check held, but the resolution drops lines it named: a person decides.
        _abort(worktree)
        report["ok"], report["held"] = False, True
        return report
    regenerated = regenerator.regenerate(worktree, proposed)
    if regenerated is None:
        _abort(worktree)
        report["ok"] = False
        report["problems"] += regenerator.problems()
        return report
    for path, content in proposed.items():
        write_exact(worktree / path, content)
    for path, data in regenerated.items():
        (worktree / path).write_bytes(data)
    run_git(["add", "--", *sorted([*proposed, *regenerated])], worktree)
    if accepted is None:
        # A resolution that drops lines is a person's decision, never replayed on its own.
        git_rerere.record(worktree)
        verified, trailer = "both sides kept", ""
    else:
        verified = (f"only the lines {accepted['by']} accepted dropped" if any(accepted["dropped"].values())
                    else "both sides kept")
        trailer = f"\nFabrique-Accepted-By: {accepted['by']}"
        if accepted["edited"]:
            trailer += f"\nFabrique-Edited-By: {accepted['by']}"
            report["edited_by"] = accepted["by"]
    run_git(
        ["-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
         "commit", "--no-verify", "-m",
         f"Merge {ref} into {branch}\n\nConflicts resolved by {resolver or 'a resolver'}; "
         f"verified by La Fabrique (markers, parse, {verified}, "
         "the rest as git merged it, no test lost).\n\nFabrique-Resolution: "
         f"{', '.join(sorted([*proposed, *regenerated]))}{trailer}"],
        worktree,
    )
    report["commit"] = _out(["rev-parse", "HEAD"], worktree)
    report["ok"] = True
    return report


async def handle_resolve(nc, msg, reply, request_body) -> None:
    """``workspace.git.resolve`` → the verified merge, or what failed; ``{"error": …}`` when refused."""
    data = request_body(msg)
    root, branch, ref, files = (data.get(k) for k in ("workspace_root", "branch", "merge", "files"))
    if not all(isinstance(v, str) for v in (root, branch, ref)) or not isinstance(files, list):
        body = {"error": {"status": 400, "message": "workspace_root, branch, merge and files are required."}}
    else:
        try:
            body = await asyncio.to_thread(resolve, root, branch, ref, files, str(data.get("resolver") or ""),
                                           data.get("accept"), data.get("lock_files"))
        except GitError as e:
            body = {"error": {"status": 409, "message": str(e)}}
    await reply(nc, msg, body)


HANDLERS = (("workspace.git.resolve", handle_resolve),)
