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
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from models.agent_run import AgentRun, Verification
from sqlmodel import Session, select

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE

CHECK_NAME = "file_shrink"
HOLD_AREA = "shrink"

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


def _is_count(value: Any) -> bool:
    """A line count the daemon measured: a non-negative whole number."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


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
        old_start, old_count, new_start, new_count = (
            int(match.group(1)),
            int(match.group(2) or "1"),
            int(match.group(3)),
            int(match.group(4) or "1"),
        )
        before_end = old_start + old_count - 1
        after_end = new_start + new_count - 1
    if before_end is None or after_end is None:
        return None
    return before_end, after_end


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


def _uncounted_reason(write: dict[str, Any]) -> str | None:
    """Why a whole-file rewrite of an existing text file has no lines to count,
    or ``None`` when it has counts or could not have lost lines."""
    if write.get("change") in ("added", "unchanged"):
        return None
    if write.get("previous_sha256") == _EMPTY_SHA256:
        return None
    if _line_counts(write) is not None:
        return None
    omitted = write.get("diff_omitted")
    return f"no diff ({omitted})" if omitted else "no diff in the daemon's report"


def _is_shrink(before: int, after: int) -> bool:
    """A loss past both limits: more than ``SHRINK_RATIO`` and ``SHRINK_MIN_LINES``."""
    removed = before - after
    return removed > SHRINK_MIN_LINES and removed > before * SHRINK_RATIO


def _shrink_of(write: dict[str, Any], counts: tuple[int, int]) -> dict[str, Any]:
    """One shrink's record: the path and the line counts, removed derived."""
    before, after = counts
    return {
        "path": write["path"],
        "lines_before": before,
        "lines_after": after,
        "removed": before - after,
    }


def _file_writes(evidence: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The daemon's reports of whole-file writes, ``None`` with none."""
    writes = (evidence or {}).get("workspace_writes")
    if not isinstance(writes, list):
        return None
    files = [
        w
        for w in writes
        if isinstance(w, dict)
        and w.get("status") == "written"
        and isinstance(w.get("path"), str)
    ]
    return files or None


def shrunk_by_task(subject: str | None) -> set[str]:
    """The files the task's title or description asks to lose lines from.

    A file is named by a repository path (a ``/`` or a known suffix) in the same
    sentence as an action verb (remove/delete/split/shrink/move). The set is
    empty when the subject names no file. The task's subject is the producer's
    record, but it only ever *excludes* a path from the check, so a title that
    names a file the delivery should not have shrunk releases it, and a title
    that names none holds nothing back.
    """
    if not subject:
        return set()
    released: set[str] = set()
    for sentence in re.split(r"(?<=[.!?])\s+|\n", subject):
        if not any(verb in sentence.lower() for verb in _SHRINK_VERBS):
            continue
        for word in re.findall(r"[\w./-]+", sentence):
            if "/" in word or any(
                word.endswith(suffix)
                for suffix in (".py", ".ts", ".tsx", ".js", ".jsx", ".md", ".json")
            ):
                released.add(word.strip(".,;:()[]\"'"))
    return released


def edit_tool_paths(evidence: dict[str, Any] | None) -> set[str]:
    """The paths the edit tool (``workspace__edit``) touched in this delivery.

    An edit-block edit changes a window, not the whole file: the daemon reports
    it separately (``tool_calls`` with ``tool == "workspace__edit"``), and a
    path it touched is never counted as a whole-file shrink.
    """
    if not evidence:
        return set()
    calls = evidence.get("tool_calls")
    if not isinstance(calls, list):
        return set()
    paths: set[str] = set()
    for call in calls:
        if not isinstance(call, dict) or call.get("tool") != "workspace__edit":
            continue
        arguments = call.get("arguments")
        path = arguments.get("path") if isinstance(arguments, dict) else None
        if isinstance(path, str):
            paths.add(path)
    return paths


def created_in_task(session: Session, run: AgentRun) -> set[str]:
    """The paths the earlier versions of *run* wrote as new files (``added``).

    A file the task created earlier in the same run never held the project's
    lines, so losing them is not a shrink of the project. Read from the evidence
    recorded for those versions (the daemon's report, never the producer's).
    """
    earlier = session.exec(
        select(Verification.evidence)
        .join(AgentRun, Verification.agent_run_id == AgentRun.id)
        .where(
            AgentRun.company_id == run.company_id,
            AgentRun.external_ref == run.external_ref,
            AgentRun.version < run.version,
        )
    ).all()
    created: set[str] = set()
    for evidence in earlier:
        for write in (
            _file_writes(evidence if isinstance(evidence, dict) else None) or []
        ):
            if write.get("change") == "added":
                created.add(write["path"])
    return created


def check(
    evidence: dict[str, Any] | None,
    released: set[str] | None = None,
    created: set[str] | None = None,
) -> dict[str, Any] | None:
    """The whole-file rewrites that removed more than both limits.

    ``None`` when the daemon reported no whole-file write. *released* are the
    paths ``shrunk_by_task`` names; *created* are the paths ``created_in_task``
    found. Both only ever exclude, so the check errs on the side of holding a
    shrink for a person rather than letting a truncation through.
    """
    writes = _file_writes(evidence)
    if not writes:
        return None
    edited = edit_tool_paths(evidence)
    released = released or set()
    created = created or set()

    rewrites: list[dict[str, Any]] = []
    shrinks: list[dict[str, Any]] = []
    uncounted: list[dict[str, str]] = []
    for write in writes:
        path = write["path"]
        if path in edited or path in released or path in created:
            continue
        if write.get("change") != "modified":
            continue
        if write.get("previous_sha256") == _EMPTY_SHA256:
            continue
        reason = _uncounted_reason(write)
        if reason:
            uncounted.append({"path": path, "reason": reason})
            continue
        rewrites.append(write)
        counts = _line_counts(write)
        assert counts is not None  # _uncounted_reason returned None
        if _is_shrink(*counts):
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
    tier check).
    """
    if not result or not result.get("held"):
        return None
    shrinks = result.get("shrinks") or []
    names = [f"{s['path']} ({s['lines_before']}->{s['lines_after']})" for s in shrinks]
    return (
        "whole-file rewrites that removed most of a file: "
        + ", ".join(names[:5])
        + (f" (and {len(names) - 5} more)" if len(names) > 5 else "")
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
    "shrunk_by_task",
]
