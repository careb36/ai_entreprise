"""Tests the delivery stopped running without removing them.

A test marked ``skip``, ``todo`` or expected to fail keeps its name, so
``tests_removed`` does not miss it, and the runner still exits 0. For the
person who relied on it, it is as lost as a removed one: ``tests_removed``
adds what ``find`` returns to its own list and holds the delivery the same way.

What is read is the unified diff the daemon computed for each test file it
wrote (``workspace_writes``), never the producer's account. ``find`` looks at
the lines the delivery added for the marks of the supported stacks (pytest and
unittest; Jest, Vitest, Mocha, Playwright and ``node:test``, with ``.only``,
which leaves out every other test of the file; Go; Rust's ``#[ignore]``;
JUnit; NUnit, xUnit and MSTest; PHPUnit and Pest; Minitest and RSpec) and
names the test each one applies to. A mark counts only when:

- the test was there before: its definition is an unchanged line of the diff,
  or the delivery also removed a definition of that name. A new test that
  arrives skipped was never relied on; the count of passed tests
  (``test_counts``) already leaves it out;
- it is new: a mark the delivery removed from the same test (its reason
  reworded, the test moved to another file) cancels one it added;
- the test is not one the task's own earlier attempts wrote (*born*).

A mark whose test is defined too far above to appear in the diff is reported
as "a test of" its file. Not read: a skip decided at run time by code outside
the test files, or a mark under a name this module does not know. A sprint's
integration compares the tests that ran by name (``release/suite_baseline``).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

MAX_LINE = 2000  # What of a line is read, so its cost is bounded.
REACH = 300  # How many lines away a mark's test is looked for.
BEFORE, INLINE, BODY, FILE = "before", "inline", "body", "file"
_JS = r"[cm]?[jt]sx?"
_QUOTED = r"\s*\(\s*(?P<q>[\"'`])(?P<name>.+?)(?P=q)"
_JS_CALL = re.compile(
    r"^\s*(?:x|f)?(?:it|test|describe|suite|context)(?:\.\w+)*(?:\([^\"'`]*\))?"
    + _QUOTED
)


@dataclass(frozen=True)
class _Stack:
    files: re.Pattern[str]
    comment: str
    # Where the test's name is defined, and each mark with where its test is:
    # on a line ``before`` the definition, ``inline``, in its ``body``, or the
    # whole ``file``. The first that matches a line is its mark.
    definition: re.Pattern[str]
    marks: tuple[tuple[str, re.Pattern[str]], ...]


_STACKS: tuple[_Stack, ...] = (
    _Stack(
        re.compile(r"^(?:test_.*|.*_test|tests?)\.py$"),
        "#",
        re.compile(r"^\s*(?:(?:async\s+)?def\s+(?P<name>test\w*)|class\s+(?P<group>\w+))\b"),
        (
            (FILE, re.compile(r"^pytestmark\b.*\b(?:skip\w*|xfail)\b")),
            (FILE, re.compile(r"\ballow_module_level\s*=\s*True")),
            (FILE, re.compile(r"^\s*pytest\.mark\.(?:skip\w*|xfail)\b")),
            (FILE, re.compile(r"^(?:\w+\s*=\s*)?pytest\.(?:importorskip|skip)\(")),
            (FILE, re.compile(r"^(?:raise\s+(?:unittest\.)?SkipTest\b|__test__\s*=\s*False)")),
            (
                BEFORE,
                re.compile(r"^\s*@(?:[\w.]+\.)?(?:skip|skipif|skipIf|skipUnless|xfail|expectedFailure)\b"),
            ),
            (BEFORE, re.compile(r"\bmarks\s*=.*\bmark\.(?:skip|skipif|xfail)\b")),
            (
                BODY,
                re.compile(
                    r"\bpytest\.(?:skip|xfail|importorskip)\(|\bself\.skipTest\(|\braise\s+(?:unittest\.)?SkipTest\b"
                    r"|\badd_marker\(.*\b(?:skip|xfail)\b"
                ),
            ),
        ),
    ),
    _Stack(
        re.compile(rf"^.+\.(?:test|spec|cy)\.{_JS}$"),
        "//",
        _JS_CALL,
        (
            # Every other test of the file is left out.
            (FILE, re.compile(r"^\s*(?:it|test|describe|suite|context)(?:\.\w+)*\.only\b")),
            (FILE, re.compile(r"^\s*f(?:it|describe|context)\s*\(\s*[\"'`]")),
            (
                INLINE,
                re.compile(
                    r"^\s*(?:it|test|describe|suite|context)(?:\.\w+)*"
                    r"\.(?:skip|todo|fixme|fails?|failing|skipIf|runIf)\b"
                ),
            ),
            (INLINE, re.compile(r"^\s*x(?:it|test|describe|context)\s*\(\s*[\"'`]")),
            (INLINE, re.compile(r"^\s*(?:it|test|describe)\b.*\{\s*(?:skip|todo)\s*:\s*(?!false)")),
            (BODY, re.compile(r"\b(?:t|ctx|context|this|test)\.(?:skip|todo|fixme)\(")),
        ),
    ),
    _Stack(
        re.compile(r"^.+_test\.go$"),
        "//",
        re.compile(r"^func\s+(?P<name>Test\w*)\s*\("),
        (
            (BODY, re.compile(r"\b\w+\.Skip(?:f|Now)?\(")),
            (FILE, re.compile(r"^//go:build\s+ignore\b")),
        ),
    ),
    _Stack(
        re.compile(r"^.+\.rs$"),
        "//",
        re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(?P<name>\w+)"),
        ((BEFORE, re.compile(r"^\s*#\[ignore\b")),),
    ),
    _Stack(
        re.compile(r"^.+(?:Tests?|Spec|IT)\.(?:java|kt|kts|groovy|scala)$"),
        "//",
        re.compile(r"\b(?:void|fun|def|class)\s+(?P<name>\w+|`[^`]+`)"),
        ((BEFORE, re.compile(r"^\s*@(?:\w+\.)*(?:Disabled\w*|Ignore)\b")),),
    ),
    _Stack(
        re.compile(r"^.+Tests?\.cs$"),
        "//",
        re.compile(r"\b(?:void|Task|class)\s+(?P<name>\w+)"),
        ((BEFORE, re.compile(r"^\s*\[.*(?:\bIgnore\b|\bExplicit\b|\bSkip\s*=\s*\S)")),),
    ),
    _Stack(
        re.compile(r"^.+Test\.php$"),
        "//",
        re.compile(r"\bfunction\s+(?P<name>\w+)|^\s*(?:it|test)" + _QUOTED.replace("name", "group")),
        ((BODY, re.compile(r"\bmarkTest(?:Skipped|Incomplete)\(|->(?:skip|todo)\(")),),
    ),
    _Stack(
        re.compile(r"^(?:test_.+|.+_(?:test|spec))\.rb$"),
        "#",
        re.compile(
            r"^\s*(?:def\s+(?P<name>test_\w+)|[xf]?(?:it|describe|context|specify|test)\s*\(?\s*(?P<q>[\"'])(?P<group>.+?)(?P=q))"
        ),
        (
            (INLINE, re.compile(r"^\s*[xf](?:it|describe|context|specify)\b")),
            (BODY, re.compile(r"^\s*(?:skip|pending)\b(?!\s*=)")),
        ),
    ),
)  # fmt: skip


def _stack(path: str) -> _Stack | None:
    pure = PurePosixPath(path.replace("\\", "/"))
    if "__tests__" in pure.parts[:-1] and re.search(rf"\.{_JS}$", pure.name):
        return _STACKS[1]
    return next((s for s in _STACKS if s.files.match(pure.name)), None)


def _name(stack: _Stack, hunk: list[tuple[str, bool]], index: int) -> str | None:
    """The test the line at *index* defines; a call whose name a formatter
    put on the next line is read with it."""
    line = hunk[index][0]
    if line.rstrip().endswith("(") and index + 1 < len(hunk):
        line = line.rstrip() + hunk[index + 1][0].strip()
    match = stack.definition.search(line)
    if not match:
        return None
    named = match.groupdict()
    return named.get("name") or named.get("group")


def _hunks(diff: str, sign: str) -> list[list[tuple[str, bool]]]:
    """One side of each hunk (``+`` the new file, ``-`` the old one):
    ``(line, whether the delivery added or removed it)``."""
    hunks: list[list[tuple[str, bool]]] = []
    for line in diff.split("\n"):
        if line.startswith("@@"):
            hunks.append([])
        elif hunks and line[:1] in (" ", sign):
            hunks[-1].append((line[1:MAX_LINE], line[0] == sign))
    return hunks


def _marks(stack: _Stack, diff: str, sign: str) -> list[tuple[str | None, str, bool]]:
    """Each mark on the changed lines of one side: ``(the test's name or
    ``None``, the marked line, whether its definition is a changed line)``."""
    found: list[tuple[str | None, str, bool]] = []
    for hunk in _hunks(diff, sign):
        for index, (line, changed) in enumerate(hunk):
            text = line.strip()
            if not changed or not text:
                continue
            place = next((p for p, mark in stack.marks if mark.search(line)), None)
            if place is None or (text.startswith(stack.comment) and place != FILE):
                continue
            if place == FILE:
                found.append(("", text, False))
                continue
            if place == INLINE:
                if name := _name(stack, hunk, index):
                    found.append((name, text, True))
                    continue
                place = BODY  # ``test.skip(condition)`` inside a test.
            after = range(index + 1, min(index + REACH, len(hunk)))
            above = range(index, max(index - REACH, -1), -1)
            defined = next(
                (
                    (name, hunk[i][1])
                    for i in (after if place == BEFORE else above)
                    if (name := _name(stack, hunk, i))
                ),
                (None, False),
            )
            found.append((defined[0], text, defined[1]))
    return found


def _names(stack: _Stack, diff: str) -> tuple[set[str], set[str]]:
    """The tests the old side of the diff defines, and those of them on a
    line the delivery removed."""
    there: set[str] = set()
    gone: set[str] = set()
    for hunk in _hunks(diff, "-"):
        for index, (_line, removed) in enumerate(hunk):
            if name := _name(stack, hunk, index):
                there.add(name)
                if removed:
                    gone.add(name)
    return there, gone


def _files(evidence: dict[str, Any] | None) -> list[tuple[str, _Stack, dict[str, Any]]]:
    """The test files the daemon reports written or deleted."""
    writes = (evidence or {}).get("workspace_writes")
    return [
        (write["path"], stack, write)
        for write in (writes if isinstance(writes, list) else [])
        if isinstance(write, dict)
        and isinstance(write.get("path"), str)
        and write.get("status") in ("written", "deleted")
        and (stack := _stack(write["path"]))
    ]


def find(
    evidence: dict[str, Any] | None, born: Counter[str] | None = None
) -> dict[str, list[dict[str, str]]]:
    """``skipped``: each test that existed and the delivery marked not to
    count (``name``, ``path``, ``mark``). ``uncounted``: the test files of a
    stack ``tests_removed`` does not read whose change has no diff."""
    files = _files(evidence)
    there: dict[str, set[str]] = {}
    gone: dict[str, set[str]] = {}
    unmarked: Counter[tuple[str, str | None]] = Counter()
    uncounted: list[dict[str, str]] = []
    for path, stack, write in files:
        diff = write.get("diff")
        if isinstance(diff, str) and diff:
            there[path], gone[path] = _names(stack, diff)
            unmarked.update((path, m[0]) for m in _marks(stack, diff, "-"))
        elif stack not in _STACKS[:2] and write.get("change") in (
            "modified",
            "deleted",
        ):
            reason = write.get("diff_omitted") or "none in the daemon's report"
            uncounted.append({"path": path, "reason": f"no diff ({reason})"})
    skipped: list[dict[str, str]] = []
    for path, stack, write in files:
        diff = write.get("diff")
        if not isinstance(diff, str) or write.get("status") != "written":
            continue
        for name, mark, defined_here in _marks(stack, diff, "+"):
            # Where the test was: here, or in the file it was moved from.
            origins = [path] + [p for p in gone if p != path and name in gone[p]]
            if earlier := next((p for p in origins if unmarked[(p, name)] > 0), None):
                unmarked[(earlier, name)] -= 1
                continue
            existed = write.get("change") != "added" and not defined_here
            existed = existed or name in there[path] or len(origins) > 1
            if not existed or (born and name and born.get(name)):
                continue
            unnamed = "a test of the file" if name is None else "every test of the file"
            entry = {"name": name or unnamed, "path": path, "mark": mark[:120]}
            if entry not in skipped:
                skipped.append(entry)
    return {"skipped": skipped, "uncounted": uncounted}


__all__ = ["find"]
