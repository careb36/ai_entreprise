"""Deterministic resolutions of a merge conflict, tried before anyone is asked (issue #781).

When a merge of the sprint integration (``sprint_integration.integrate``)
stops at a conflict, the shapes below are resolved by rule, without an agent:

- ``identical``: every conflict region has the same text on both sides.
- ``union-lines``: a file under ``changelog.d/`` (fragments are append-only)
  whose regions only add lines to the merge base on each side: our lines, then
  the lines theirs added.
- ``union-json``: a ``.json`` file whose sides, parsed, merge key by key (a
  key added, changed or removed on one side only; a list both sides only
  appended to); a key changed differently on both sides is a real conflict.
  The text keeps the file's own layout (each region becomes our lines and the
  entries theirs added, commas put right) and must parse to exactly the merged
  document; a file written the way ``json.dumps`` writes it may be written
  again that way. This covers the i18n catalogues and ``contexts.json``.
- ``rerere``: when no rule applies, the resolution ``git rerere`` recorded
  for the same conflict (``git_rerere``: recorded only for merges the daemon
  verified and committed, but read as a claim). It must pass every check a
  DevOps resolution passes, the text outside the regions included, and write
  no line that is in none of base, ours and theirs.
- ``lock-regenerated``: a dependency lock file is never merged as text, by
  none of the rules above. Once every other file of the merge is resolved, its
  package manager writes it again in the sandbox (``lock_regen``, issue #1014);
  what the daemon read of that run is the file's ``observed``.

All or nothing per merge (as ``git_resolve``): only when every conflicted
file of the merge resolves this way, and each passes ``git_resolve``'s checks
(no marker left, it parses, every line either side added is kept), is the
merge committed, as La Fabrique, with a message naming each file's method.
Otherwise nothing is written and the conflict is reported as before.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import git_rerere
import git_resolve
import lock_files
import lock_regen
from git_workspace import COMMITTER, run_git

UNION_LINE_FOLDERS = ("changelog.d/",)
_MISSING = object()


class _Conflict(Exception):
    """Both sides changed the same JSON value differently."""


def _same(a: Any, b: Any) -> bool:
    if a is _MISSING or b is _MISSING:
        return a is b
    # Strict: ``1 == True`` in Python, not in JSON.
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _list_union(base: list, ours: list, theirs: list) -> list:
    """Ours, then what theirs appended; only when both sides kept base as a prefix."""
    n = len(base)
    if not (all(_same(x, y) for x, y in zip(base, ours[:n])) and len(ours) >= n
            and all(_same(x, y) for x, y in zip(base, theirs[:n])) and len(theirs) >= n):
        raise _Conflict()
    merged = list(ours)
    for item in theirs[n:]:
        if not any(_same(item, have) for have in merged):
            merged.append(item)
    return merged


def merge_json(base: Any, ours: Any, theirs: Any) -> Any:
    """The three-way merge of parsed JSON values; raises ``_Conflict`` on a real one."""
    if _same(ours, theirs):
        return ours
    if _same(ours, base):
        return theirs
    if _same(theirs, base):
        return ours
    if isinstance(ours, dict) and isinstance(theirs, dict):
        base = base if isinstance(base, dict) else {}
        merged: Dict[str, Any] = {}
        for key in [*ours, *(k for k in theirs if k not in ours)]:
            value = merge_json(base.get(key, _MISSING), ours.get(key, _MISSING), theirs.get(key, _MISSING))
            if value is not _MISSING:
                merged[key] = value
        return merged
    if isinstance(ours, list) and isinstance(theirs, list):
        return _list_union(base if isinstance(base, list) else [], ours, theirs)
    raise _Conflict()


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _parse(text: Optional[str]) -> Any:
    return json.loads(text, object_pairs_hook=_no_duplicates)


def _lines(text: str) -> List[str]:
    return [line if line.endswith("\n") else line + "\n" for line in text.splitlines(keepends=True)]


def _added(base: List[str], side: List[str], key) -> Optional[List[str]]:
    """The lines *side* added to *base*, when it only added (base is a subsequence); else ``None``."""
    want = [key(line) for line in base]
    i, added = 0, []
    for line in side:
        if i < len(want) and key(line) == want[i]:
            i += 1
        else:
            added.append(line)
    return added if i == len(want) else None


def _union_region(region: Dict[str, str], key) -> Optional[List[str]]:
    """Our lines, then the lines theirs added; ``None`` unless both sides only added."""
    base, ours, theirs = (_lines(region[n]) for n in ("base", "ours", "theirs"))
    extra = _added(base, theirs, key)
    if _added(base, ours, key) is None or extra is None:
        return None
    return ours + extra


def _plain(line: str) -> str:
    return line.rstrip("\n")


def _no_comma(line: str) -> str:
    return line.rstrip().rstrip(",")


def union_lines(marked: str) -> Optional[str]:
    regions = git_resolve.regions_of(marked)
    texts = [_union_region(r, _plain) for r in regions]
    if not regions or any(t is None for t in texts):
        return None
    return git_resolve.apply_regions(marked, ["".join(t) for t in texts])


def _depth_change(line: str) -> int:
    """Brackets opened minus closed on *line*, outside JSON strings."""
    depth, in_string, escaped = 0, False, False
    for char in line:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
    return depth


def _fix_commas(lines: List[str], after: str) -> List[str]:
    """Each entry at the region's own level ends with a comma, the last only when another follows."""
    out, ends, depth = list(lines), [], 0
    for i, line in enumerate(out):
        depth += _depth_change(line)
        if depth == 0 and line.strip() and not line.rstrip().endswith(("{", "[")):
            ends.append(i)
    follows = bool(after.strip()) and not after.lstrip().startswith(("}", "]"))
    for i in ends:
        out[i] = out[i].rstrip().rstrip(",") + ("," if i != ends[-1] or follows else "") + "\n"
    return out


def _json_layout(marked: str, merged: Any) -> Optional[str]:
    """The file with each region as our lines plus theirs' new entries, if it parses to *merged*."""
    regions = git_resolve.regions_of(marked)
    texts = []
    for region in regions:
        lines = _union_region(region, _no_comma)
        if lines is None:
            return None
        texts.append("".join(_fix_commas(lines, region.get("after") or "")))
    text = git_resolve.apply_regions(marked, texts) if regions else None
    try:
        return text if text is not None and _same(_parse(text), merged) else None
    except ValueError:
        return None


def _json_dumped(ours: str, theirs: str, merged: Any) -> Optional[str]:
    """*merged* written as ``json.dumps`` writes, when both sides were written exactly that way."""
    for indent in (2, 4):
        for ascii_only in (False, True):
            def dump(value):
                return json.dumps(value, indent=indent, ensure_ascii=ascii_only) + "\n"
            if dump(_parse(ours)) == ours and dump(_parse(theirs)) == theirs:
                return dump(merged)
    return None


def union_json(marked: str, base: Optional[str], ours: str, theirs: str) -> Optional[str]:
    try:
        merged = merge_json(_parse(base) if base is not None else {}, _parse(ours), _parse(theirs))
    except (ValueError, _Conflict):
        return None
    return _json_layout(marked, merged) or _json_dumped(ours, theirs, merged)


def resolve_file(path: str, marked: str, base: Optional[str], ours: str, theirs: str):
    """``(content, method)`` for one conflicted file, or ``(None, None)``."""
    regions = git_resolve.regions_of(marked)
    if regions and all(r["ours"] == r["theirs"] for r in regions):
        content = git_resolve.apply_regions(marked, [r["ours"] for r in regions])
        if content is not None:
            return content, "identical"
    if path.startswith(UNION_LINE_FOLDERS):
        content = union_lines(marked)
        if content is not None:
            return content, "union-lines"
    if path.endswith(".json"):
        content = union_json(marked, base, ours, theirs)
        if content is not None:
            return content, "union-json"
    return None, None


def resolve_merge(worktree: Path, ref: str, branch: str,
                  locks: Optional[lock_regen.Regenerator] = None) -> Optional[List[Dict[str, Any]]]:
    """Commit the stopped merge of *ref* when every conflicted file resolves by rule.

    *locks* regenerates the conflicted lock files, or notes why it could not
    (``notes``); without it they are a person's. The files with their method, or ``None`` with nothing written (the
    caller aborts the merge and reports the conflict).
    """
    out = run_git(["diff", "--name-only", "--diff-filter=U"], worktree, check=False).stdout
    conflicted = [f for f in out.splitlines() if f]
    locks = locks or lock_regen.Regenerator()
    regenerable = locks.begin(worktree, [f for f in conflicted if lock_files.is_lock_file(f)])
    if not conflicted or len(conflicted) > git_resolve.MAX_FILES:
        return None
    # Read before ``_diff3`` writes each file again with markers (and records the conflicts).
    replayed = git_rerere.replay(worktree, conflicted)
    proposed: Dict[str, str] = {}
    resolved: List[Dict[str, Any]] = []
    for path in conflicted:
        if lock_files.is_lock_file(path):
            continue
        base, ours, theirs = (git_resolve._stage(worktree, n, path) for n in (1, 2, 3))
        marked = git_resolve._diff3(worktree, path) if ours is not None and theirs is not None else None
        if marked is None or len(marked.encode()) > git_resolve.MAX_FILE_BYTES:
            return None
        content, method = resolve_file(path, marked, base, ours, theirs)
        # A union-json resolution may rewrite the file as json.dumps does; its own
        # check is the merged document, so the text outside the regions is not compared.
        if content is None and path in replayed and not git_rerere.own_lines(base, ours, theirs, replayed[path]):
            content, method = replayed[path], "rerere"
        compare = method == "rerere"
        if content is None or not git_resolve._check_file(worktree, path, content, compare_outside=compare)["ok"]:
            return None
        proposed[path] = content
        resolved.append({"path": path, "method": method})
    regenerated = locks.regenerate(worktree, proposed) if regenerable else None
    if regenerated is None:
        return None
    resolved += [{"path": n["path"], "method": lock_regen.METHOD, "observed": n["observed"]} for n in locks.notes]
    for path, content in proposed.items():
        git_resolve.write_exact(worktree / path, content)
    for path, data in regenerated.items():
        (worktree / path).write_bytes(data)
    run_git(["add", "--", *sorted([*proposed, *regenerated])], worktree)
    git_rerere.record(worktree)
    name, email = COMMITTER
    said = ", ".join(f"{r['method']} {r['path']}" for r in resolved)
    checks = "markers, parse, both sides kept"
    if any(r["method"] == "rerere" for r in resolved):
        checks += "; a replayed resolution also the rest as git merged it, no test lost, no line of its own"
    if regenerated:
        checks += "; a lock file written by its package manager in the sandbox, which changed nothing else"
    run_git(
        ["-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
         "commit", "--no-verify", "-m",
         f"Merge {ref} into {branch}\n\nConflicts resolved by La Fabrique (deterministic: {said}); "
         f"verified by La Fabrique ({checks}).\n\nFabrique-Resolution: "
         f"{', '.join(sorted([*proposed, *regenerated]))}"],
        worktree,
    )
    return resolved
