"""The Verifier's ``out_of_scope`` check: deletions the task never asked for.

Sprint 5, task 19 (issue #782, point 2): asked to apply named page widths, a
delivery also deleted 48 lines of ``.sprint-rbc*`` styles from
``index.css``. Harmless that time, but nothing flagged it.

What is counted comes from the daemon's diff of each write
(``workspace_writes``), never the producer's account. A *deletion block* is a
hunk that only removes lines, at least ``MIN_LINES`` of them. It is out of
scope when none of its names (identifiers and CSS selectors of at least four
characters) appears in the task's text (title, description, acceptance) or on
a line the delivery added elsewhere (code moved, not dropped), and the task
neither names the file nor asks to remove or clean up code.

Each block is listed with its first lines, for QA to accept or send back. A
block of ``HOLD_LINES`` lines or more is a reason for a person
(``hold_reason``; the caller raises the ``risk_tier`` check to ``high``):
deleting a lot of unrelated code is a decision, not a review detail.

Pure: no database, no I/O.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

CHECK_NAME = "out_of_scope"
HOLD_AREA = "scope"
MIN_LINES = 10
HOLD_LINES = 40
SHOWN = 10
SAMPLE_LINES = 3

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")
_NAME = re.compile(r"[.#]?[A-Za-z_][\w-]{3,}")
_CLEANUP = re.compile(
    r"\b(remove|delete|drop|clean ?up|prune|dead code|unused|refactor|rewrite)\w*",
    re.IGNORECASE,
)
# Words that name nothing: a block made only of these says nothing about scope.
_COMMON = frozenset(
    {
        "return", "const", "import", "from", "export", "default", "function",
        "class", "self", "none", "true", "false", "null", "this", "with",
        "else", "elif", "while", "async", "await", "type", "interface",
        "public", "private", "static", "void", "string", "number", "display",
        "color", "width", "height", "margin", "padding", "border",
    }
)  # fmt: skip


def deletion_blocks(diff: str) -> list[list[str]]:
    """The hunks of *diff* that only remove lines, as their removed lines."""
    blocks: list[list[str]] = []
    removed: list[str] | None = None
    added = 0

    def close() -> None:
        if removed is not None and not added and len(removed) >= MIN_LINES:
            blocks.append(removed)

    for line in diff.split("\n"):
        if _HUNK.match(line):
            close()
            removed, added = [], 0
        elif removed is None or line.startswith(("---", "+++")):
            continue
        elif line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added += 1
    close()
    return blocks


def names(lines: list[str]) -> set[str]:
    """The identifiers and selectors on *lines*, lower case, common words left out."""
    found = set()
    for line in lines:
        for token in _NAME.findall(line):
            bare = token.lstrip(".#").lower()
            if bare not in _COMMON:
                found.add(bare)
    return found


def _added_text(writes: list[dict[str, Any]]) -> str:
    out = []
    for write in writes:
        for line in str(write.get("diff") or "").split("\n"):
            if line.startswith("+") and not line.startswith("+++"):
                out.append(line[1:])
    return "\n".join(out).lower()


def _names_file(path: str, task: str) -> bool:
    name = PurePosixPath(path).name.lower()
    stem = PurePosixPath(path).stem.lower()
    return name in task or (len(stem) >= 4 and stem in task)


def check(
    evidence: dict[str, Any] | None, task_text: str | None
) -> dict[str, Any] | None:
    """The deletion blocks no requirement asked for; ``None`` when there is
    no deletion block to judge (or the task asks to remove or clean up code)."""
    task = (task_text or "").lower()
    if _CLEANUP.search(task):
        return None
    writes = [
        w
        for w in (evidence or {}).get("workspace_writes") or []
        if isinstance(w, dict) and isinstance(w.get("diff"), str) and w.get("path")
    ]
    added = _added_text(writes)
    blocks: list[dict[str, Any]] = []
    for write in writes:
        if _names_file(write["path"], task):
            continue
        for removed in deletion_blocks(write["diff"]):
            found = names(removed)
            if not found or any(n in task or n in added for n in found):
                continue
            blocks.append(
                {
                    "path": write["path"],
                    "removed": len(removed),
                    "first_lines": [l.strip() for l in removed[:SAMPLE_LINES]],
                }
            )
    if not blocks:
        return None
    held = [b for b in blocks if b["removed"] >= HOLD_LINES]
    listed = "; ".join(
        f"{b['path']} (-{b['removed']} lines: {' | '.join(b['first_lines'])})"
        for b in blocks[:SHOWN]
    ) + (f"; and {len(blocks) - SHOWN} more" if len(blocks) > SHOWN else "")
    return {
        "name": CHECK_NAME,
        "outcome": "pass",
        "blocks": blocks,
        "held": bool(held),
        "observation": (
            f"{len(blocks)} deletion(s) the task does not mention: {listed}. "
            "QA accepts or sends back each one"
            + (
                f"; {len(held)} of {HOLD_LINES}+ lines wait for a person"
                if held
                else ""
            )
        ),
    }


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """Why a person decides: unrelated deletions of ``HOLD_LINES`` lines or more."""
    if not result or not result.get("held"):
        return None
    big = [b for b in result["blocks"] if b["removed"] >= HOLD_LINES]
    return "deletions the task does not mention: " + ", ".join(
        f"{b['path']} (-{b['removed']})" for b in big[:5]
    )


__all__ = [
    "CHECK_NAME",
    "HOLD_AREA",
    "HOLD_LINES",
    "MIN_LINES",
    "check",
    "deletion_blocks",
    "hold_reason",
    "names",
]
