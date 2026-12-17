"""What the platform measures of a merge resolution beyond markers and parsing (issue #781).

``git_resolve`` commits a resolution only when what it observes holds. These
are three of its observations, pure functions of the texts git holds and the
text proposed, so a resolver's report never decides them:

- **Outside the conflicts, git's merge byte for byte** (``outside_regions``):
  whatever a resolution sends (each region's text, or a file whole), the text
  between the conflict regions must be exactly what git merged on its own,
  each piece starting and ending on a line boundary, as ``apply_regions``
  writes it (so ``footer`` cannot become ``# footer``). A whole-file answer
  that keeps every added line but rewrites a hunk git merged cleanly is
  refused (the ``git checkout --ours`` trap of sprint 5, the other way round).
- **No test removed** (``missing_tests``): every test either side holds is
  still in the resolution, unless a side deleted it relative to the merge base
  (then dropping it is that side's work). Tests are read by parsing (Python:
  test functions and classes) or by a scanner that skips comments and strings
  (``js_test_scan``, a JS or TS test file), named with their class or suites
  and counted, never from the resolver's report. When they cannot be read,
  the result is ``unverifiable`` and the resolution is refused.
- **Named drops** (``match_drops``): a resolver may name a line it drops,
  with a reason. That is a claim. The lines git's stages say were lost are
  matched against it: a lost line the resolver did not name fails the
  resolution; when every lost line was named, the resolution is never
  committed by the platform, it waits for a person (the risk tier: dropping
  either side's work is a person's decision).
- **A person's acceptance** (``valid_acceptance``, ``acceptance_differs``): a
  person who read the held proposal may accept it, naming the lines the daemon
  showed dropped. The resolution is checked again from the start, and
  committed only when every other check holds and the lines it drops now are
  exactly those the person accepted, per file (a branch that moved since
  would drop others). A person may also edit the held proposal first
  (``edited``): the regions are then the person's own text, a claim checked
  like any other, and an edit that keeps both sides accepts no dropped line.
"""

import ast
import re
from collections import Counter
from typing import Any, Callable, Dict, List, Optional

from js_test_scan import Unverifiable, declared_tests

MAX_DROPS = 200
MAX_DROP_LINE = 2_000
MAX_DROP_REASON = 500
_JS_TEST_FILE = re.compile(r"\.(test|spec)\.(m|c)?(j|t)sx?$")


def _line_start(text: str, index: int, floor: int) -> bool:
    """Whether *index* in *text* starts a line, or nothing lies between *floor* and it."""
    return index == floor or text[index - 1] == "\n"


def outside_regions(marked: str, content: str, region: "re.Pattern[str]") -> Optional[List[str]]:
    """The text of each conflict region of *content*, when the rest is *marked*'s; else ``None``.

    *marked* is the file with git's diff3 markers; the text between its
    regions (git's own merge) must appear in *content* in order, starting it
    and ending it. Each region's text is whole lines (empty, or ending with
    a newline), so every piece after the head starts a line. The earliest
    such placement of each piece leaves the most room for the rest, so a
    left-to-right search decides whether one exists.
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
        while index >= 0 and not _line_start(content, index, at):
            index = content.find(piece, index + 1, end)
        if index < 0:
            return None
        texts.append(content[at:index])
        at = index + len(piece)
    if end < at or not _line_start(content, end, at):
        return None
    texts.append(content[at:end])
    return texts


def _python_tests(text: str) -> Counter:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as e:
        raise Unverifiable(f"does not parse: {type(e).__name__}") from e
    names: Counter = Counter()

    def visit(body: list, prefix: str) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                names[prefix + node.name] += 1
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                names[prefix + node.name] += 1
                visit(node.body, f"{prefix}{node.name}.")

    visit(tree.body, "")
    return names


def is_test_file(path: str) -> bool:
    return path.endswith(".py") or bool(_JS_TEST_FILE.search(path))


def defined_tests(path: str, text: Optional[str]) -> Counter:
    """Each test *text* defines, named with its class or suites, and how many times.

    Raises ``Unverifiable`` when the file cannot be read; call it only for
    ``is_test_file(path)``. A side without the file defines none.
    """
    if text is None:
        return Counter()
    if path.endswith(".py"):
        return _python_tests(text)
    return declared_tests(text)


def missing_tests(path: str, base: Optional[str], ours: Optional[str], theirs: Optional[str],
                  resolved: str) -> Optional[Dict[str, Any]]:
    """The tests a side holds that *resolved* lost, with the counts; ``None`` when not a test file.

    ``unverifiable`` names why the tests could not be read; the caller then
    refuses the resolution rather than report them kept.
    """
    if not is_test_file(path):
        return None
    try:
        base_names, our_names, their_names, after = (
            defined_tests(path, t) for t in (base, ours, theirs, resolved)
        )
    except Unverifiable as e:
        return {"required": None, "kept": None, "missing": [], "unverifiable": str(e)[:300]}
    removed_by_a_side = (base_names - our_names) | (base_names - their_names)
    required = (our_names | their_names) - removed_by_a_side
    missing = required - after
    total, lost = sum(required.values()), sum(missing.values())
    return {"required": total, "kept": total - lost, "missing": sorted(missing.elements()),
            "unverifiable": None}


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


MAX_ACCEPTED_BY = 200


def valid_acceptance(accept: Any) -> Optional[Dict[str, Any]]:
    """*accept* as ``{"by", "dropped": {path: Counter((side, line))}, "edited"}``, or ``None`` when malformed."""
    if not isinstance(accept, dict):
        return None
    by, dropped, edited = accept.get("by"), accept.get("dropped"), accept.get("edited", False)
    if not isinstance(by, str) or not by.strip() or len(by) > MAX_ACCEPTED_BY or not isinstance(dropped, dict):
        return None
    if not isinstance(edited, bool):
        return None
    out: Dict[str, Counter] = {}
    for path, lines in dropped.items():
        if not isinstance(path, str) or not isinstance(lines, list) or len(lines) > MAX_DROPS:
            return None
        seen: Counter = Counter()
        for entry in lines:
            if not isinstance(entry, dict):
                return None
            side, line = entry.get("side"), entry.get("line")
            if side not in ("ours", "theirs") or not isinstance(line, str) or len(line) > MAX_DROP_LINE:
                return None
            seen[(side, line)] += 1
        out[path] = seen
    if not edited and not any(out.values()):
        return None  # Nothing to accept: a resolution that drops nothing needs no person.
    # A person's edit that keeps both sides accepts no dropped line: it must drop none.
    return {"by": " ".join(by.split()), "dropped": out, "edited": edited}


def acceptance_differs(files: List[Dict[str, Any]], accepted: Dict[str, Counter]) -> List[str]:
    """The files whose observed drops are not exactly the accepted ones; empty when they match."""
    observed = {f["path"]: Counter((d["side"], d["line"]) for d in f.get("dropped") or []) for f in files}
    paths = set(observed) | {p for p, lines in accepted.items() if lines}
    return sorted(p for p in paths if observed.get(p, Counter()) != accepted.get(p, Counter()))
