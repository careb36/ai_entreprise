"""The Verifier's ``tests_removed`` check: test definitions a delivery lost.

Design: ``docs/design/move-and-delete-files.md`` (Residual risk). In sprint 6
(2026-11-24) a Developer delivered a whole 642-line test file with empty
content and rewrote two other test files from memory: the old tests were gone
and nothing counted them.

What is counted comes from the daemon's report of each file it wrote or
deleted (``workspace_writes``): the unified diff of the file's bytes before
and after, which the daemon computed from the disk (``vscode-daemon/file_diff.py``).
Never the producer's account. For every test file (``test_*.py``,
``*_test.py``, ``*.test.*`` and ``*.spec.*`` scripts), a removed line that
defines a test (Python ``def test_…``/``async def test_…`` at any indent, a
JavaScript ``it("…")``/``test("…")`` call) takes that name away and an added
line gives it back. The names are summed over the whole delivery, so a test
moved to another test file of the same delivery is not lost, nor one whose
signature line changed. A name removed more often than it is added is lost.

A lost name is a reason for a person, not a fault, as a protected path is
(``protected_check``): a test may be removed on purpose (a feature taken out,
a test renamed), and a count of names cannot tell that from a test thrown
away. The check passes with the names in ``removed`` and the observation, and
the ``risk_tier`` check rises to ``high`` (``risk.held_for_a_person``), so the
task waits for a person at every autonomy level, except for the names sent
back below.

A test file the delivery modified or deleted without a diff in the report
(too large, cut for the reply's size, binary, an older daemon) cannot be
counted: the check is ``unverifiable`` and names it.

**A test newly marked skipped, todo or expected to fail** counts as lost too
(``skipped``, ``tests_skipped``, for every supported stack): it keeps its name
and stops saying anything. It is held for a person like a removed one.

**A test the task wrote itself.** A name the task's own earlier attempts
added (on balance: added minus removed, over the diffs the daemon observed for
the earlier versions of the same run, ``born_in_task``) is not lost when a
later attempt renames or drops it: it never was the project's. In the #780
rerun, task 21 created ``Dashboard.wideScreens.test.tsx`` in its first attempt
and reworded its three tests in the fourth, and the rewording held an approved
delivery for a person. Those names are listed as ``task_born`` in the check.

**Sent back when it is clearly the Developer's mistake** (issue #782, point
4). A lost name every one of whose removals came from a whole-file rewrite of
a test file that already existed (``file_shrink.is_whole_file_rewrite``: the
daemon's ``written``/``modified`` report with a non-empty ``previous_sha256``,
no ``edits_applied`` from an edit block, and a path the edit tool never
touched, ``file_shrink.edit_tool_paths``) is a test rewritten from memory: the
check is ``refuted`` with those names in ``sent_back``, and the delivery gate
sends the delivery back to the Developer with them (``delivery_gate``), not
to a person. Unless the task's title or description asks to remove tests
(``asks_to_remove_tests``: a verb of removal and a word naming tests both in
the text, read from the backlog item, a claim of intent that only ever keeps
the hold). A test lost through an edit block, the edit tool or a deleted
file, or in a task that asks to remove tests, keeps the hold for a person.

Not caught: a test whose body was hollowed out under the same name, a test
added under a removed test's name, tests written by a console producer (its
report has no diffs), test files outside these name patterns, and a test an
earlier refuted attempt removed that the delivery does not touch again.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import PurePosixPath
from typing import Any

from models.agent_run import AgentRun, Verification
from sqlmodel import Session, select

from services.evidence import file_shrink, tests_skipped

CHECK_NAME = "tests_removed"
HOLD_AREA = "tests"
_QUOTED = 20
SEND_BACK_INSTRUCTION = (
    "restore each of these tests in its file (keep its name and assertions) "
    "and change test files with edit blocks, never by rewriting the whole file"
)

# The verbs that say a task means tests to go (with a word naming tests).
_REMOVAL_VERBS = frozenset(
    {
        *(
            f"{stem}{end}"
            for stem in ("remov", "delet", "renam", "replac", "rewrit", "mov")
            for end in ("e", "es", "ed", "ing")
        ),
        *("drop", "drops", "dropped", "dropping", "rewritten", "rewrote"),
        *("split", "splits", "splitting", "prune", "prunes", "pruned"),
        *("consolidate", "consolidates", "merge", "merges", "merged"),
        *("deprecate", "deprecates", "deprecated", "obsolete", "retire"),
    }
)
_TEST_WORDS = frozenset(
    {"test", "tests", "testcase", "testcases", "spec", "specs", "suite", "suites"}
)

# The sha256 of no bytes: a file that held nothing had no test to lose.
_EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
_PY_FILE = re.compile(r"^(?:test_.*|.*_test)\.py$")
_JS_FILE = re.compile(r"^.+\.(?:test|spec)\.(?:[cm]?[jt]sx?)$")
_PY_TEST = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)\s*\(")
_JS_TEST = re.compile(
    r"^\s*(?:it|test)(?:\.(?:only|skip|todo|concurrent|fails))*\s*\(\s*"
    r"(?P<q>[\"'`])(?P<name>.+?)(?P=q)"
)


def is_test_file(path: str) -> bool:
    """A file a test runner collects by its name."""
    name = PurePosixPath(path.replace("\\", "/")).name
    return bool(_PY_FILE.match(name) or _JS_FILE.match(name))


def _test_name(path: str, line: str) -> str | None:
    if path.endswith(".py"):
        match = _PY_TEST.match(line)
        return match.group(1) if match else None
    match = _JS_TEST.match(line)
    return match.group("name") if match else None


def diff_tests(path: str, diff: str) -> tuple[list[str], list[str]]:
    """The test names on the removed and on the added lines of one file's diff."""
    removed: list[str] = []
    added: list[str] = []
    in_body = False
    for line in diff.split("\n"):
        if line.startswith("@@"):
            in_body = True  # Before the first hunk, ---/+++ are the header.
            continue
        if not in_body or not line or line[0] not in "+-":
            continue
        name = _test_name(path, line[1:])
        if name:
            (removed if line[0] == "-" else added).append(name)
    return removed, added


def _uncounted_reason(write: dict[str, Any]) -> str | None:
    """Why a test file's change has no diff to count, or ``None`` when it has one
    or could not have lost a test (a new file, an unchanged one)."""
    if write.get("change") in ("added", "unchanged"):
        return None
    if write.get("previous_sha256") == _EMPTY_SHA256:
        return None
    if isinstance(write.get("diff"), str) and write["diff"]:
        return None
    omitted = write.get("diff_omitted")
    return f"no diff ({omitted})" if omitted else "no diff in the daemon's report"


def _test_writes(evidence: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The daemon's reports of written or deleted test files, ``None`` with none."""
    writes = (evidence or {}).get("workspace_writes")
    if not isinstance(writes, list):
        return None
    files = [
        w
        for w in writes
        if isinstance(w, dict)
        and w.get("status") in ("written", "deleted")
        and isinstance(w.get("path"), str)
        and is_test_file(w["path"])
    ]
    return files or None


def born_in_task(session: Session, run: AgentRun) -> Counter[str]:
    """The test names the earlier versions of *run* added, on balance.

    Read from the evidence recorded for those versions (the daemon's diffs,
    never the producer's account). A name an earlier attempt removed as often
    as it added is not counted, so a test of the project that an attempt
    deleted and wrote back stays the project's. A run with no ``company_id``
    or ``external_ref`` has no earlier versions: nothing was born in the task.
    """
    if run.company_id is None or run.external_ref is None:
        return Counter()
    earlier = session.exec(
        select(Verification.evidence)
        .join(AgentRun, Verification.agent_run_id == AgentRun.id)
        .where(
            AgentRun.company_id == run.company_id,
            AgentRun.external_ref == run.external_ref,
            AgentRun.version < run.version,
        )
    ).all()
    added: Counter[str] = Counter()
    removed: Counter[str] = Counter()
    for evidence in earlier:
        for write in (
            _test_writes(evidence if isinstance(evidence, dict) else None) or []
        ):
            if _uncounted_reason(write):
                continue
            gone, new = diff_tests(write["path"], write.get("diff") or "")
            removed.update(gone)
            added.update(new)
    return added - removed


def asks_to_remove_tests(subject: str | None) -> bool:
    """Whether the task's title or description asks to remove tests.

    A verb of removal (remove, delete, rename, replace, rewrite, drop...) and a
    word naming tests (test, tests, spec, a test file's name) both anywhere in
    the text. Deliberately broad: it only ever keeps a lost test on hold for a
    person instead of sending the delivery back.
    """
    if not subject:
        return False
    words = [w.strip(".-") for w in re.findall(r"[a-z0-9_.\-/]+", subject.lower())]
    if not any(w in _REMOVAL_VERBS for w in words):
        return False
    return any(
        w in _TEST_WORDS or w.startswith("test_") or is_test_file(w) for w in words
    )


def _rewritten_paths(
    evidence: dict[str, Any] | None, files: list[dict[str, Any]]
) -> set[str]:
    """The test files the delivery rewrote whole: an existing file written
    without an edit block (``edits_applied``) and never touched by the edit tool."""
    edited = file_shrink.edit_tool_paths(evidence)
    return {
        w["path"]
        for w in files
        if file_shrink.is_whole_file_rewrite(w)
        and not w.get("edits_applied")
        and w["path"] not in edited
    }


def check(
    evidence: dict[str, Any] | None,
    born: Counter[str] | None = None,
    subject: str | None = None,
) -> dict[str, Any] | None:
    """The test names the delivery removed and did not add back anywhere in it,
    less those the task's earlier attempts added (*born*, ``born_in_task``).

    A lost name removed only by whole-file rewrites is ``sent_back`` (the check
    is refuted) unless the task's text (*subject*) asks to remove tests; every
    other lost name is ``held`` for a person.

    A test that existed and the delivery marked not to count (``skipped``,
    ``tests_skipped``) is held too.

    ``None`` when the daemon reported no write or deletion of a test file.
    """
    files = _test_writes(evidence) or []
    marked = tests_skipped.find(evidence, born)
    if not files and not marked["skipped"] and not marked["uncounted"]:
        return None
    removed: Counter[str] = Counter()
    added: Counter[str] = Counter()
    removed_from: dict[str, str] = {}
    removed_in: dict[str, set[str]] = {}
    uncounted: list[dict[str, str]] = list(marked["uncounted"])
    for write in files:
        path = write["path"]
        reason = _uncounted_reason(write)
        if reason:
            uncounted.append({"path": path, "reason": reason})
            continue
        gone, new = diff_tests(path, write.get("diff") or "")
        removed.update(gone)
        added.update(new)
        for name in gone:
            removed_from.setdefault(name, path)
            removed_in.setdefault(name, set()).add(path)
    gross = removed - added
    own = gross & (born or Counter())
    lost = gross - own
    task_born = sorted(own)
    listed = [
        {"name": name, "path": removed_from[name], "count": count}
        for name, count in sorted(
            lost.items(), key=lambda kv: (removed_from[kv[0]], kv[0])
        )
    ]
    asked = asks_to_remove_tests(subject)
    rewritten = set() if asked else _rewritten_paths(evidence, files)
    sent_back = [t for t in listed if removed_in[t["name"]] <= rewritten]
    held = [t for t in listed if t not in sent_back]
    # One already listed as removed (``it`` turned into ``xit``) is told once.
    skipped = [t for t in marked["skipped"] if t["name"] not in lost]
    parts = []
    if sent_back:
        parts.append(
            f"{sum(t['count'] for t in sent_back)} test definition(s) lost when "
            f"the delivery rewrote whole test file(s) and not added back anywhere "
            f"in the delivery: {_shown(sent_back)}; {SEND_BACK_INSTRUCTION}"
        )
    if held:
        parts.append(
            f"{sum(t['count'] for t in held)} test definition(s) removed and not "
            f"added back anywhere in the delivery, a person decides: {_shown(held)}"
        )
    if skipped:
        parts.append(
            f"{len(skipped)} existing test(s) newly marked skipped, todo or "
            f"expected to fail, a person decides: {_shown(skipped)}"
        )
    if files and not listed and not skipped:
        counted = len(files) + len(marked["uncounted"]) - len(uncounted)
        parts.append(
            f"no test lost in {counted} test file(s): "
            f"{sum(removed.values())} definition(s) removed, "
            f"{sum(added.values())} added"
        )
    if task_born:
        shown = ", ".join(task_born[:_QUOTED])
        parts.append(
            f"{sum(own.values())} test definition(s) the task's earlier attempts "
            f"added, not counted as lost: {shown}"
        )
    if uncounted:
        parts.append(
            "not counted: "
            + ", ".join(f"{u['path']} ({u['reason']})" for u in uncounted[:_QUOTED])
        )
    if sent_back:
        outcome = "refuted"
    else:
        outcome = "unverifiable" if uncounted else "pass"
    return {
        "name": CHECK_NAME,
        "outcome": outcome,
        "observation": "; ".join(parts),
        "removed": listed,
        "sent_back": sent_back,
        "skipped": skipped,
        "task_asks_removal": asked,
        "task_born": task_born,
        "uncounted": uncounted,
        "held": bool(held or skipped),
    }


def _shown(tests: list[dict[str, Any]]) -> str:
    """The first ``_QUOTED`` lost names with their files, and how many more."""
    shown = ", ".join(f"{t['name']} ({t['path']})" for t in tests[:_QUOTED])
    more = f" (and {len(tests) - _QUOTED} more)" if len(tests) > _QUOTED else ""
    return shown + more


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """The reason the ``risk_tier`` check rises to ``high``, or ``None``.

    Only the held names: those ``sent_back`` go to the Developer instead."""
    if not result or not result.get("held"):
        return None
    sent = {t["name"] for t in result.get("sent_back") or []}
    removed = [t["name"] for t in result.get("removed") or [] if t["name"] not in sent]
    skipped = [f"{t['name']} ({t['path']})" for t in result.get("skipped") or []]
    return "; ".join(
        f"tests {what} by the delivery: "
        + ", ".join(names[:5])
        + (f" (and {len(names) - 5} more)" if len(names) > 5 else "")
        for what, names in (("removed", removed), ("newly skipped", skipped))
        if names
    )
