"""What the platform measures of a merge resolution beyond markers and parsing (issue #781).

``git_resolve`` commits a resolution only when what it observes holds. These
are three of its observations, pure functions of the texts git holds and the
text proposed, so a resolver's report never decides them:

- **Outside the conflicts, git's merge byte for byte** (``outside_regions``):
  whatever a resolution sends (each region's text, or a file whole), the text
  between the conflict regions must be exactly what git merged on its own. A
  whole-file answer that keeps every added line but rewrites a hunk git
  merged cleanly is refused (the ``git checkout --ours`` trap of sprint 5, the
  other way round).
- **No test removed** (``missing_tests``): every test either side holds is
  still in the resolution, unless a side deleted it relative to the merge base
  (then dropping it is that side's work). Test names are read by parsing
  (Python) or by a call pattern (``it``/``test``/``describe`` in a JS or TS
  test file), never from the resolver's report.
- **Named drops** (``match_drops``): a resolver may name a line it drops,
  with a reason. That is a claim. The lines git's stages say were lost are
  matched against it: a lost line the resolver did not name fails the
  resolution; when every lost line was named, the resolution is never
  committed by the platform, it waits for a person (the risk tier: dropping
  either side's work is a person's decision).
"""

import ast
import re
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, Set

MAX_DROPS = 200
MAX_DROP_LINE = 2_000
MAX_DROP_REASON = 500
_JS_TEST_FILE = re.compile(r"\.(test|spec)\.(m|c)?(j|t)sx?$")
_JS_TEST = re.compile(r"""\b(?:it|test|describe)(?:\.(?:only|skip|each\([^)]*\)))?\(\s*(['"`])((?:(?!\1).){1,300})\1""")


def outside_regions(marked: str, content: str, region: "re.Pattern[str]") -> Optional[List[str]]:
    """The text of each conflict region of *content*, when the rest is *marked*'s; else ``None``.

    *marked* is the file with git's diff3 markers; the text between its
    regions (git's own merge) must appear in *content* in order, starting it
    and ending it. The earliest placement of each piece leaves the most room
    for the rest, so a left-to-right search decides whether one exists.
    """
    found = list(region.finditer(marked))
    if not found:
        return None
    pieces, last = [], 0
    for m in found:
        pieces.append(marked[last:m.start()])
        last = m.end()
    pieces.append(marked[last:])
    head, tail, middle = pieces[0], pieces[-1], pieces[1:-1]
    if not content.startswith(head) or len(content) < len(head) + len(tail) or not content.endswith(tail):
        return None
    end = len(content) - len(tail)
    texts, at = [], len(head)
    for piece in middle:
        index = content.find(piece, at, end)
        if index < 0:
            return None
        texts.append(content[at:index])
        at = index + len(piece)
    texts.append(content[at:end])
    return texts


def _python_tests(text: str) -> Optional[Set[str]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    names: Set[str] = set()

    def visit(body: list, prefix: str) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                names.add(prefix + node.name)
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                names.add(prefix + node.name)
                visit(node.body, f"{prefix}{node.name}.")

    visit(tree.body, "")
    return names


def defined_tests(path: str, text: Optional[str]) -> Optional[Set[str]]:
    """The tests *text* defines, or ``None`` when *path* is not a test file read here."""
    if text is None:
        return set() if path.endswith(".py") or _JS_TEST_FILE.search(path) else None
    if path.endswith(".py"):
        return _python_tests(text)
    if _JS_TEST_FILE.search(path):
        return {m.group(2) for m in _JS_TEST.finditer(text)}
    return None


def missing_tests(path: str, base: Optional[str], ours: Optional[str], theirs: Optional[str],
                  resolved: str) -> Optional[Dict[str, Any]]:
    """The tests a side holds that *resolved* lost, with the counts; ``None`` when not measured."""
    sides = [defined_tests(path, t) for t in (base, ours, theirs)]
    after = defined_tests(path, resolved)
    if any(s is None for s in sides) or after is None:
        return None
    base_names, our_names, their_names = sides
    removed_by_a_side = (base_names - our_names) | (base_names - their_names)
    required = (our_names | their_names) - removed_by_a_side
    missing = sorted(required - after)
    return {"required": len(required), "kept": len(required) - len(missing), "missing": missing}


def valid_drops(drops: Any) -> Optional[List[Dict[str, str]]]:
    """*drops* as ``[{side, line, reason}]``, or ``None`` when any entry is malformed."""
    if drops is None:
        return []
    if not isinstance(drops, list) or len(drops) > MAX_DROPS:
        return None
    out = []
    for drop in drops:
        if not isinstance(drop, dict):
            return None
        side, line, reason = drop.get("side"), drop.get("line"), drop.get("reason")
        if side not in ("ours", "theirs") or not isinstance(line, str) or not isinstance(reason, str):
            return None
        if not line.strip() or "\n" in line or len(line) > MAX_DROP_LINE:
            return None
        if not reason.strip() or len(reason) > MAX_DROP_REASON:
            return None
        out.append({"side": side, "line": line, "reason": reason.strip()})
    return out


def match_drops(lost: Dict[str, List[str]], drops: List[Dict[str, str]],
                same: Callable[[str], str]) -> Dict[str, Any]:
    """Lost lines against the named drops: ``undeclared`` per side, ``dropped`` (named and lost), ``not_lost``."""
    named: Dict[str, Counter] = {"ours": Counter(), "theirs": Counter()}
    reasons: Dict[tuple, str] = {}
    for drop in drops:
        key = same(drop["line"])
        named[drop["side"]][key] += 1
        reasons.setdefault((drop["side"], key), drop["reason"])
    undeclared: Dict[str, List[str]] = {}
    dropped: List[Dict[str, str]] = []
    not_lost: List[Dict[str, str]] = []
    for side in ("ours", "theirs"):
        gone = Counter(lost.get(side) or [])
        rest = gone - named[side]
        if rest:
            undeclared[side] = sorted(rest.elements())
        for line in sorted((gone & named[side]).elements()):
            dropped.append({"side": side, "line": line, "reason": reasons[(side, line)]})
        for line in sorted((named[side] - gone).elements()):
            not_lost.append({"side": side, "line": line})
    return {"undeclared": undeclared, "dropped": dropped, "not_lost": not_lost}
