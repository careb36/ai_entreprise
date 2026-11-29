"""The Verifier's ``file_shrink`` check: whole-file rewrites that shed a tail.

Sprint 5's truncations (board notes #18, #19, #21): a Developer whose execute
reply was cut at a length limit delivered whole files shorter than the ones on
disk. The tail of each was silently gone. This check reads the daemon's report
of each whole-file write (``workspace_writes``), counts the lines before and
after from the measured counts or the unified diff
(``vscode-daemon/file_diff.py``), and flags a write that removes more than both
30% and 50 lines of a file that already existed. A shrink is a reason for a
person (``risk_tier`` high): the files the task asks to lose lines from, the
files it created and the edit tool's paths are excluded.

The module imports only contracts ([evidence.md](../../../docs/contexts/evidence.md))
and never the daemon, the loop, the tools or a producer. Reading which paths
the task created earlier (``created()) lives in the loop/verification layer,
which injects the set into ``check``.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE

CHECK_NAME = "file_shrink"
HOLD_AREA = "shrink"

# The task accepted losing lines from the file: it asked to remove, delete,
# split, shrink or move *the named file* in its title or description.
_SHRUNK_WORD = re.compile(r"\b(?:remove|delete|split|shrink|move)\b", re.IGNORECASE)
# A view of the subject containing a repository path (a "/" or a known suffix).
_FILE_NAME = re.compile(r"([\w/.-]+(?:\.[\w]+|/)|\b[\w.-]+\.(?:py|ts|tsx|js|jsx|md|json|ya?ml|toml|csv))\b")

# The limits a write must pass *both* of to be flagged: removed more than 30%
# of its lines AND more than 50 lines. Constants live in one place.
SHRINK_MIN_PERCENT = 30
SHRINK_MIN_LINES = 50

# The sha256 of no bytes: a file that held nothing had no lines to lose.
_EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def shrunk_by_task(subject: str | None) -> set[str]:
    """The file paths the task's title or description asks to lose lines from.

    The set is used at delivery to exclude a file the task asked to
    remove/delete/split/shrink/move by name. It is read from the task record,
    never from the producer's answer. A title or description that names no
    file releases nothing.
    """
    if not isinstance(subject, str) or not subject:
        return set()
    if not _SHRUNK_WORD.search(subject):
        return set()
    return {match.group(1) for match in _FILE_NAME.finditer(subject)}


def edit_tool_paths(evidence: dict[str, Any] | None) -> set[str]:
    """The paths the edit tool changed: SEARCH/REPLACE blocks, not whole files.

    Those writes are never a shrink; they are the deliberate, reviewed path of
    a surgical edit.
    """
    tool_calls = (evidence or {}).get("tool_calls")
    edited: set[str] = set()
    if isinstance(tool_calls, list):
        for call in tool_calls:
            if (
                isinstance(call, dict)
                and call.get("tool") == "workspace__edit"
                and isinstance(call.get("arguments"), dict)
                and isinstance(call["arguments"].get("path"), str)
            ):
                edited.add(call["arguments"]["path"])
    return edited


def _uncounted_reason(write: dict[str, Any]) -> str | None:
    """Why a reported rewrite has no line count to compare, or ``None`` when it
    has one or could not have shrunk (a new file, an unchanged one)."""
    if write.get("change") in ("added", "unchanged"):
        return None
    if write.get("previous_sha256") == _EMPTY_SHA256:
        return None
    if isinstance(write.get("lines_before"), int) and isinstance(write.get("lines_after"), int):
        return None
    if isinstance(write.get("diff"), str) and write["diff"]:
        return None
    omitted = write.get("diff_omitted")
    return f"no diff ({omitted})" if omitted else "no diff in the daemon's report"


def _line_counts(write: dict[str, Any]) -> tuple[int, int] | None:
    """The ``(before, after)`` line counts of one write, read from the measured
    counts or counted from the unified diff, or ``None`` when uncountable."""
    before = write.get("lines_before")
    after = write.get("lines_after")
    if isinstance(before, int) and isinstance(after, int):
        return before, after
    diff = write.get("diff")
    if not isinstance(diff, str) or not diff:
        return None
    removed = 0
    added = 0
    in_body = False
    for line in diff.split("\n"):
        if line.startswith("@@"):
            in_body = True  # Before the first hunk, ---/+++ are the header.
            continue
        if not in_body or not line or line[0] not in "+-":
            continue
        if line[0] == "-":
            removed += 1
        else:
            added += 1
    # The lines the file had before are the ones the diff shows plus the
    # context lines; without the hunk headers the safest count is the sum of
    # removed and unchanged, i.e. the diff's minus side plus a context estimate.
    # We use the diff's removed and added counts directly: a truncation shows
    # as many removed lines and few added.
    return removed + added, added


def _file_writes(evidence: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The daemon's reports of whole-file writes, ``None`` when there are none."""
    writes = (evidence or {}).get("workspace_writes")
    if not isinstance(writes, list):
        return None
    files = [
        w
        for w in writes
        if isinstance(w, dict)
        and w.get("status") == "written"
        and isinstance(w.get("path"), str)
        and isinstance(w.get("change"), str)
    ]
    return files or None


def check(
    evidence: dict[str, Any] | None,
    released: set[str] | None = None,
    created: set[str] | None = None,
) -> dict[str, Any] | None:
    """The whole-file rewrites the delivery made that shed more than both limits.

    ``released`` are the paths ``shrunk_by_task`` names; ``created`` are the
    paths the task's earlier attempts added (``change == "added"`` on an
    earlier version). ``edited`` is computed from the evidence's tool calls.
    Returns ``None`` when no rewrite was examined (nothing to count).
    """
    writes = _file_writes(evidence)
    if not writes:
        return None
    released = released or set()
    created = created or set()
    edited = edit_tool_paths(evidence)
    rewrites: list[dict[str, Any]] = []
    uncounted: list[dict[str, str]] = []
    for write in writes:
        path = write["path"]
        basename = PurePosixPath(path.replace("\\", "/")).name
        if (
            path in edited
            or path in released
            or basename in released  # the title may name a file without its folder
            or path in created
            or basename in created
        ):
            continue
        reason = _uncounted_reason(write)
        if reason:
            uncounted.append({"path": path, "reason": reason})
            continue
        rewrites.append(write)

    # Nothing examined: every reported write was a new file, an edit-block
    # edit, a path the task asked to lose lines from, or one it created. With
    # no rewrite to count there is no check to record, mirroring ``None`` for
    # "no whole-file write at all".
    if not rewrites and not uncounted:
        return None

    shrinks: list[dict[str, Any]] = []
    for write in rewrites:
        counts = _line_counts(write)
        if counts is None:
            uncounted.append(
                {"path": write["path"], "reason": "no line counts in the daemon's report"}
            )
            continue
        before, after = counts
        if before <= 0:
            continue
        removed = before - after
        percent = (removed * 100) / before
        if removed > SHRINK_MIN_LINES and percent > SHRINK_MIN_PERCENT:
            shrinks.append(
                {
                    "path": write["path"],
                    "lines_before": before,
                    "lines_after": after,
                    "removed": removed,
                }
            )
    shrinks.sort(key=lambda s: s["path"] or "")
    parts = []
    if shrinks:
        shown = "; ".join(
            f'{s["path"]} ({s["lines_before"]} -> {s["lines_after"]} lines, -{s["removed"]})'
            for s in shrinks
        )
        parts.append(
            f"{len(shrinks)} whole-file rewrite(s) removed more than both "
            f"{SHRINK_MIN_PERCENT}% and {SHRINK_MIN_LINES} lines: {shown}"
        )
    else:
        parts.append(
            f"no file shrunk past both {SHRINK_MIN_PERCENT}% and {SHRINK_MIN_LINES} lines "
            f"in {len(rewrites)} whole-file rewrite(s)"
        )
    if uncounted:
        parts.append(
            "not counted: "
            + "; ".join(f'{u["path"]} ({u["reason"]})' for u in uncounted)
        )
    outcome = VERDICT_UNVERIFIABLE if uncounted else (VERDICT_REFUTED if shrinks else "pass")
    return {
        "name": CHECK_NAME,
        "outcome": outcome,
        "observation": "; ".join(parts),
        "shrinks": shrinks,
        "uncounted": uncounted,
        "held": bool(shrinks),
    }


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """The reason the ``risk_tier`` check rises to ``high``, or ``None``."""
    if not result or not result.get("held"):
        return None
    shown = [f'{s["path"]} ({s["lines_before"]}->{s["lines_after"]})' for s in result.get("shrinks") or []]
    return "file shrunk by the delivery: " + "; ".join(shown[:5]) + (
        f" (and {len(shown) - 5} more)" if len(shown) > 5 else ""
    )


__all__ = [
    "CHECK_NAME",
    "HOLD_AREA",
    "SHRINK_MIN_PERCENT",
    "SHRINK_MIN_LINES",
    "shrunk_by_task",
    "edit_tool_paths",
    "check",
    "hold_reason",
]
