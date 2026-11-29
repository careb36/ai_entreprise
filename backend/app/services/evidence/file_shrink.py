"""The Verifier's ``file_shrink`` check: a whole-file rewrite that drops most of a file.

A Developer whose execute reply is cut at a length limit (or who rewrites a
file "from memory") delivers a whole file shorter than the one on disk: the
tail of the old file is silently gone. Sprint 5 lost three frontend test files
this way (board notes #18, #19, #21): each was truncated and had to be restored
byte-for-byte from ``main``.

What is counted comes from the daemon's report of each whole-file write
(``workspace_writes``): the unified diff of the file's bytes before and after,
which the daemon computed from the disk (``vscode-daemon/file_diff.py``), never
the producer's account. A write removes more than both ``SHRINK_RATIO`` of the
file's lines and ``SHRINK_MIN_LINES`` lines, on a file that already existed
(``change == "modified"``, a non-empty ``previous_sha256``). A loss that small
is left to the person reviewing the diff.

Excluded, because the loss is intended or not the delivery's:
  * files the task asks to delete or shrink, named in the task's title or
    description alongside an action verb (remove/delete/split/shrink/move);
  * files the task created earlier in the same run (``change == "added"`` on an
    earlier version, or an empty ``previous_sha256``: it never held the lines);
  * edit-block edits (``workspace__edit``), which the daemon keeps apart and
    which change a window, not the whole file; a path the edit tool touched is
    never a whole-file shrink.

A shrink is a reason for a person, not a fault by itself: a whole-file rewrite
may be a genuine refactor. The check refutes the delivery and sets ``held``,
and the ``risk_tier`` check rises to ``high`` (``risk.held_for_a_person``), so
the task always waits for a person.

A whole-file rewrite of an existing text file with no diff to count (too
large, cut for the reply's size, binary, an older daemon) cannot be counted:
the check is ``unverifiable`` and names it, so a silent truncation is never
read as a pass.

Not caught: a file shrunk by a series of small edits, a file shrunk under a
new name (a delete plus an add), and a file whose lines were reflowed (many
lines joined, none lost).

It imports only the contracts config (the daemon's diff parsing helpers it
shares with ``tests_removed``) and the platform context (the risk tier), and
nothing that calls the daemon, the loop, the tools or a producer.

``task_context(session, run)`` reads what ``check`` excludes: the task's
subject (exclusion by intent) and the paths its earlier versions created
(exclusion by ownership), from the run's recorded evidence and the backlog
item's text, never from the producer's claims. When the run has no ``external_ref``
or ``company_id`` (a benchmark, an unsaved run), the task context is empty:
no file is released and none is created, so every whole-file rewrite is
counted.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from models import BacklogItem
from models.agent_run import AgentRun, Verification
from sqlmodel import Session, select

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE

CHECK_NAME = "file_shrink"
HOLD_AREA = "files"
# The worker's runs name their task ``task-<backlog item id>`` (``touched``).
TASK_REF = "task-"

# The two limits of one rule: a loss past both is held for a person.
SHRINK_RATIO = 0.30
SHRINK_MIN_LINES = 50

# The actions that say the task means a file to lose lines (or go away).
_SHRINK_VERBS = (
    "remove",
    "removes",
    "removed",
    "removing",
    "delete",
    "deletes",
    "deleted",
    "deleting",
    "split",
    "splits",
    "split-off",
    "shrink",
    "shrinks",
    "shrinking",
    "shrunk",
    "move",
    "moves",
    "moved",
    "moving",
)

# The sha256 of no bytes: a file that held nothing had no line to lose.
_EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
_QUOTED = 20
# ``@@ -old_start,old_count +new_start,new_count @@`` — git's hunk header.
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _line_counts(write: dict[str, Any]) -> tuple[int, int] | None:
    """The file's line count before and after a whole-file write, or ``None``.

    Prefers counts the daemon measured (``lines_before``/``lines_after``, or a
    ``lines`` with the diff's deletions to rebuild the old size); falls back to
    the unified diff's hunk headers, then to ``additions``/``deletions``. A
    write the daemon could not count (no diff, no counts) returns ``None``.
    """
    before, after = write.get("lines_before"), write.get("lines_after")
    if _is_count(before) and _is_count(after):
        return int(before), int(after)

    diff = write.get("diff")
    if isinstance(diff, str) and diff:
        counted = _counts_from_diff(diff)
        if counted is not None:
            return counted

    lines = write.get("lines")
    if _is_count(lines):
        deletions = write.get("deletions")
        if _is_count(deletions):
            return int(lines) + int(deletions), int(lines)
    return None


def _counts_from_diff(diff: str) -> tuple[int, int] | None:
    """The before/after sizes from a unified diff's hunk headers.

    A hunk ``@@ -a,b +c,d @@`` means the old file had ``b`` lines starting at
    ``a`` (difflib's 1-based rows), so its size is ``a + b - 1`` at the last
    hunk; likewise the new file's is ``c + d - 1``. ``None`` when the diff has
    no hunk header.
    """
    before_end = after_end = None
    for line in diff.split("\n"):
        match = _HUNK.match(line)
        if not match:
            continue
        old_start, old_count = int(match.group(1)), match.group(2)
        new_start, new_count = int(match.group(3)), match.group(4)
        old_lines = 1 if old_count is None else int(old_count)
        new_lines = 1 if new_count is None else int(new_count)
        # A hunk's start is 1-based; the file's length is start + count - 1,
        # so a single hunk ``@@ -1,200 +1,80 @@`` is 200 old and 80 new lines.
        before_end = old_start + old_lines - 1
        after_end = new_start + new_lines - 1
    if before_end is None or after_end is None:
        return None
    return before_end, after_end


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_whole_file_rewrite(write: dict[str, Any]) -> bool:
    """A write that replaced a file that already existed, wholly.

    ``added`` (a new file), ``unchanged`` (nothing to lose), ``deleted`` (a
    removal, not a shrink) and every status other than ``written`` are no
    rewrite; neither is a write of a file that held nothing (an empty or
    missing ``previous_sha256``).
    """
    if write.get("status") != "written":
        return False
    if write.get("change") != "modified":
        return False
    previous = write.get("previous_sha256")
    return isinstance(previous, str) and previous != _EMPTY_SHA256


def _path(write: dict[str, Any]) -> str | None:
    path = write.get("path")
    return path if isinstance(path, str) and path else None


def edit_tool_paths(evidence: dict[str, Any] | None) -> set[str]:
    """The paths the edit tool (``workspace__edit``) changed, whole or partial.

    Read from the run's tool observations: ``tool_calls`` naming the edit tool,
    and the edited files the daemon kept apart (``tool_edit_files``). A path
    here is never a whole-file shrink, however its diff reads. This is a
    boundary against the edit tool's writes, so a path edited in a window is
    excluded even when the diff shows the whole file rewritten.
    """
    evidence = evidence or {}
    paths: set[str] = set()
    for edited in evidence.get("tool_edit_files") or []:
        if isinstance(edited, dict) and isinstance(edited.get("path"), str):
            paths.add(edited["path"])
    for call in evidence.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        name = str(call.get("tool") or call.get("name") or "")
        if not name.endswith("__edit"):
            continue
        arguments = call.get("arguments") or call.get("args") or {}
        if isinstance(arguments, dict) and isinstance(arguments.get("path"), str):
            paths.add(arguments["path"])
    return paths


def shrunk_by_task(subject: str | None) -> set[str]:
    """The file names the task's title or description asks to delete or shrink.

    A verb of loss near a path names that file as one the task means to lose
    lines from: ``"split task_projection.py"``, ``"remove the old dashboard"``,
    ``"shrink the snapshot"``. Matched by the file's basename or its stem, so a
    task that says "the dashboard" releases ``Dashboard.tsx``; a task that
    names no file releases none. This is a claim of intent read from the text,
    never a fault, and only ever narrows what is flagged.
    """
    if not subject:
        return set()
    words = re.findall(r"[A-Za-z0-9_.\-/]+", subject.lower())
    released: set[str] = set()
    for index, word in enumerate(words):
        if word not in _SHRINK_VERBS:
            continue
        # The verb's object: the next word that looks like a file or folder.
        for later in words[index + 1 : index + 4]:
            token = PurePosixPath(later.replace("\\", "/")).name
            if "." in token or "/" in later:
                released.add(token)
            stem = token.rsplit(".", 1)[0]
            if stem:
                released.add(stem)
    return released


def _released(path: str, released: set[str]) -> bool:
    """Whether *path* is one the task asks to lose lines from (``shrunk_by_task``)."""
    name = PurePosixPath(path.replace("\\", "/")).name.lower()
    stem = name.rsplit(".", 1)[0]
    return name in released or (bool(stem) and stem in released)


def task_subject(session: Session, run: AgentRun) -> str | None:
    """The task's title+description for this run, read from the backlog item.

    ``shrunk_by_task`` reads the intent from this text: a file the task names
    with an action verb (split/remove/shrink) is excluded from the flag. A run
    with no ``external_ref`` (a benchmark, an unsaved run) has no task context:
    nothing is released.
    """
    ref = run.external_ref or ""
    if not ref.startswith(TASK_REF) or not ref[len(TASK_REF) :].isdigit():
        return None
    item = session.get(BacklogItem, int(ref[len(TASK_REF) :]))
    if item is None:
        return None
    title, description = item.title, item.description
    parts = [p for p in (title, description) if isinstance(p, str) and p]
    return " ".join(parts) if parts else None


def task_context(session: Session, run: AgentRun) -> tuple[set[str], set[str]]:
    """``(released, created)`` for ``check``: the files the task's text asks
    to lose lines from and the paths its earlier versions created."""
    return shrunk_by_task(task_subject(session, run)), created_in_task(session, run)


def created_in_task(session: Session, run: AgentRun) -> set[str]:
    """The paths the earlier versions of *run* created, read from their evidence.

    A file the task added itself never held the project's lines, so a later
    attempt rewriting it short loses only its own lines. A path an earlier
    attempt added and a later one modified stays the task's the whole way; an
    empty ``previous_sha256`` counts as created too. A run with no
    ``company_id`` or ``external_ref`` has no earlier versions: nothing is
    created.
    """
    if run.company_id is None or run.external_ref is None:
        return set()
    created: set[str] = set()
    earlier = session.exec(
        select(Verification.evidence)
        .join(AgentRun, Verification.agent_run_id == AgentRun.id)
        .where(
            AgentRun.company_id == run.company_id,
            AgentRun.external_ref == run.external_ref,
            AgentRun.version < run.version,
        )
    ).all()
    for evidence in earlier:
        writes = (
            (evidence or {}).get("workspace_writes")
            if isinstance(evidence, dict)
            else None
        )
        for write in writes or []:
            if not isinstance(write, dict):
                continue
            if write.get("change") == "added" or write.get("previous_sha256") in (
                None,
                _EMPTY_SHA256,
            ):
                path = _path(write)
                if path and write.get("status") == "written":
                    created.add(path)
    return created


def _shrink_of(write: dict[str, Any], counts: tuple[int, int]) -> dict[str, Any]:
    """One flagged shrink: the path, the lines before and after, and the loss."""
    before, after = counts
    return {
        "path": _path(write),
        "lines_before": before,
        "lines_after": after,
        "removed": before - after,
    }


def _is_shrink(counts: tuple[int, int]) -> bool:
    """Whether a write removes more than both ``SHRINK_RATIO`` and ``SHRINK_MIN_LINES``."""
    before, after = counts
    if before <= 0 or after >= before:
        return False
    removed = before - after
    return removed > SHRINK_RATIO * before and removed > SHRINK_MIN_LINES


def check(
    evidence: dict[str, Any] | None,
    released: set[str] | None = None,
    created: set[str] | None = None,
) -> dict[str, Any] | None:
    """The whole-file writes that removed most of a file the delivery did not create.

    ``released`` are the files the task asks to lose lines from and
    ``created`` the files the task added earlier in the run (``task_context``
    reads both); both only ever narrow the flag. ``None`` when the daemon
    reported no whole-file rewrite of an existing file.

    A rewrite of an existing file with no diff to count is ``unverifiable`` and
    named; a shrink past both limits refutes with the shrinks in ``shrinks``
    and ``held`` set, and the ``risk_tier`` check rises to ``high``
    (``hold_reason``). The observation carries each shrink's path, its lines
    before and after, in one place for review.
    """
    writes = (evidence or {}).get("workspace_writes")
    if not isinstance(writes, list):
        return None
    released = released or set()
    created = created or set()
    edited = edit_tool_paths(evidence)

    rewrites = [w for w in writes if isinstance(w, dict) and is_whole_file_rewrite(w)]
    rewrites = [
        w
        for w in rewrites
        if (p := _path(w))
        and p not in created
        and p not in edited
        and not _released(p, released)
    ]
    if not rewrites:
        return None

    shrinks: list[dict[str, Any]] = []
    uncounted: list[dict[str, str]] = []
    for write in rewrites:
        counts = _line_counts(write)
        if counts is None:
            omitted = write.get("diff_omitted")
            path = _path(write) or ""
            uncounted.append(
                {
                    "path": path,
                    "reason": f"no diff ({omitted})"
                    if omitted
                    else "no diff or line counts in the daemon's report",
                }
            )
            continue
        if _is_shrink(counts):
            shrinks.append(_shrink_of(write, counts))

    shrinks.sort(key=lambda s: s["path"] or "")
    parts: list[str] = []
    if shrinks:
        shown = "; ".join(
            f"{s['path']} ({s['lines_before']} -> {s['lines_after']} lines, "
            f"-{s['removed']})"
            for s in shrinks[:_QUOTED]
        )
        more = f" (and {len(shrinks) - _QUOTED} more)" if len(shrinks) > _QUOTED else ""
        parts.append(
            f"{len(shrinks)} whole-file rewrite(s) removed more than both "
            f"{int(SHRINK_RATIO * 100)}% and {SHRINK_MIN_LINES} lines, a person "
            f"decides: {shown}{more}"
        )
    else:
        parts.append(
            f"no file shrunk past both {int(SHRINK_RATIO * 100)}% and "
            f"{SHRINK_MIN_LINES} lines in {len(rewrites) - len(uncounted)} "
            f"whole-file rewrite(s)"
        )
    if uncounted:
        parts.append(
            "not counted: "
            + ", ".join(f"{u['path']} ({u['reason']})" for u in uncounted[:_QUOTED])
        )

    outcome = (
        VERDICT_REFUTED if shrinks else (VERDICT_UNVERIFIABLE if uncounted else "pass")
    )
    return {
        "name": CHECK_NAME,
        "outcome": outcome,
        "observation": "; ".join(parts),
        "shrinks": shrinks,
        "uncounted": uncounted,
        "held": bool(shrinks),
    }


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """The reason the ``risk_tier`` check rises to ``high``, or ``None``.

    A shrink is a reason for a person, not a refutation on its own: the
    delivery may be a genuine refactor. Setting the reason holds it at every
    autonomy level through ``risk.held_for_a_person`` (the caller passes the
    tier check). The reason carries the send-back hint for the Developer:
    deliver large files with edit blocks, not whole-file writes.
    """
    if not result or not result.get("held"):
        return None
    shrinks = result.get("shrinks") or []
    names = [f"{s['path']} ({s['lines_before']}->{s['lines_after']})" for s in shrinks]
    return (
        "whole-file rewrites that removed most of a file: "
        + ", ".join(names[:5])
        + (f" (and {len(names) - 5} more)" if len(names) > 5 else "")
        + " — deliver large files with edit blocks, not whole-file writes"
    )


__all__ = [
    "CHECK_NAME",
    "HOLD_AREA",
    "SHRINK_MIN_LINES",
    "SHRINK_RATIO",
    "check",
    "created_in_task",
    "edit_tool_paths",
    "hold_reason",
    "is_whole_file_rewrite",
    "shrunk_by_task",
    "task_context",
    "task_subject",
]
