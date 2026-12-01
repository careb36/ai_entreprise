"""The Verifier's ``out_of_scope`` check: deletions and changes the task never asked for.

Sprint 5, task 19 (issue #782, point 2): asked to apply named page widths, a
delivery also deleted 48 lines of ``.sprint-rbc*`` styles from ``index.css``
and changed ``.badge-priority-low`` from ``text-gray-400`` to
``text-gray-500``. Harmless that time, but nothing flagged it.

What is counted comes from the daemon's diff of each write
(``workspace_writes``), never the producer's account. A diff is read as
*change groups*: runs of removed and added lines between context lines.

- A *deletion block* is a hunk that only removes lines, or a group of a mixed
  hunk that only removes lines, at least ``MIN_LINES`` of them. It is out of
  scope when none of its names (identifiers and CSS selectors of at least four
  characters) is related to the task's text (title, description and the
  acceptance criteria it covers) or appears on a line the delivery added
  elsewhere (code moved, not dropped).
- A *changed block* is a group that removes and adds lines. It is out of
  scope when none of the names on its lines is related to the task's text,
  and none of the names it edits (on one side and not the other) is edited,
  added or removed by another group of the delivery: a change nothing else in
  the delivery needs. A group whose words and numbers, in order, are the
  same on both sides (whitespace, punctuation, a trailing comma) is not
  listed; swapped arguments are a change.

A name is related to the task when the task's text contains it, or it
contains one of the task's own words. Lock files are never judged; neither is
a file the task names, nor any file when the task asks to remove, clean up,
refactor or rewrite code.

Each block gets an id (``S1``, ``S2``…), its hunk and a key the platform
computes over its path, kind and hunk (``block_key``), for QA to accept or
send back one by one, across attempts (``loop/worker/scope_review.py``).
``normalize`` gives a check recorded before blocks had ids the same shape, so
a review in flight never drops a block. A deletion block of
``HOLD_LINES`` lines or more, or more than ``SHOWN`` blocks, is a reason for a
person (``hold_reason``; the caller raises the ``risk_tier`` check to
``high``): deleting a lot of unrelated code is a decision, not a review detail.

Pure: no database, no I/O.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import PurePosixPath
from typing import Any

CHECK_NAME = "out_of_scope"
HOLD_AREA = "scope"
MIN_LINES = 10
HOLD_LINES = 40
SHOWN = 10
SAMPLE_LINES = 3
HUNK_LINES = 12
LINE_CHARS = 200
KIND_DELETED = "deleted"
KIND_CHANGED = "changed"

_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@")
_NAME = re.compile(r"[.#]?[A-Za-z_][\w-]{3,}")
_WORD = re.compile(r"[a-z_][\w-]{3,}")
_TOKEN = re.compile(r"[\w.#-]+")
_CLEANUP = re.compile(
    r"\b(remove|delete|drop|clean ?up|prune|dead code|unused|refactor|rewrite)\w*",
    re.IGNORECASE,
)
# Lock files change with any dependency; their lines name no requirement.
_LOCK = re.compile(r"(\.lock|-lock\.json|-lock\.ya?ml|^go\.sum)$")
# Words that name nothing: a block made only of these says nothing about scope.
_COMMON = frozenset(
    {
        "return", "const", "import", "from", "export", "default", "function",
        "class", "self", "none", "true", "false", "null", "this", "with",
        "else", "elif", "while", "async", "await", "type", "interface",
        "public", "private", "static", "void", "string", "number", "display",
        "color", "width", "height", "margin", "padding", "border", "apply",
    }
)  # fmt: skip
# Words of a task's prose that say nothing about which code it touches.
_PROSE = frozenset(
    {
        "that", "when", "then", "into", "each", "every", "should", "must",
        "have", "will", "only", "also", "which", "there", "their", "after",
        "before", "given", "make", "makes", "show", "shows", "used", "uses",
        "user", "users", "where", "what", "does", "being", "about", "other",
    }
)  # fmt: skip


def _groups(diff: str) -> list[dict[str, Any]]:
    """The change groups of *diff*: ``removed``, ``added``, the old ``line``
    where each starts, and whether its hunk only removes (``pure``)."""
    hunks: list[list[dict[str, Any]]] = []
    group: dict[str, Any] | None = None
    old = 0
    for line in diff.split("\n"):
        if m := _HUNK.match(line):
            hunks.append([])
            group, old = None, int(m.group(1))
        elif not hunks or line.startswith(("---", "+++", "\\")):
            continue
        elif line.startswith(("-", "+")):
            if group is None:
                group = {"removed": [], "added": [], "line": old}
                hunks[-1].append(group)
            if line.startswith("-"):
                group["removed"].append(line[1:])
                old += 1
            else:
                group["added"].append(line[1:])
        else:
            group = None
            old += 1
    out: list[dict[str, Any]] = []
    for hunk in hunks:
        if hunk and not any(g["added"] for g in hunk):
            # A hunk that only removes is one block, as it always was.
            merged = [line for g in hunk for line in g["removed"]]
            out.append(
                {"removed": merged, "added": [], "line": hunk[0]["line"], "pure": True}
            )
        else:
            out += [{**g, "pure": False} for g in hunk]
    return out


def deletion_blocks(diff: str) -> list[list[str]]:
    """The deletion blocks of *diff*, as their removed lines."""
    return [g["removed"] for g in _groups(diff) if _is_deletion(g)]


def _is_deletion(group: dict[str, Any]) -> bool:
    return not group["added"] and len(group["removed"]) >= MIN_LINES


def names(lines: list[str]) -> set[str]:
    """The identifiers and selectors on *lines*, lower case, common words left out."""
    found = set()
    for line in lines:
        for token in _NAME.findall(line):
            bare = token.lstrip(".#").lower()
            if bare not in _COMMON:
                found.add(bare)
    return found


def task_words(task: str) -> set[str]:
    """The task's own words that may name code: four characters or more."""
    return {w for w in _WORD.findall(task) if w not in _COMMON and w not in _PROSE}


def _related(found: set[str], task: str, words: set[str]) -> bool:
    return any(n in task or any(w in n for w in words) for n in found)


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


def _edited(group: dict[str, Any]) -> set[str]:
    """The names a group edits: on one side and not the other (all, when one
    side is empty)."""
    return names(group["removed"]) ^ names(group["added"])


def _changes_tokens(group: dict[str, Any]) -> bool:
    """Whether a group changes any word or number, not only spacing or
    punctuation (a trailing comma, a reindent). The words are compared in
    order and with their repeats: ``f(a, b)`` to ``f(b, a)`` is a change."""

    def tokens(lines: list[str]) -> list[str]:
        return [t for line in lines for t in _TOKEN.findall(line)]

    return tokens(group["removed"]) != tokens(group["added"])


def _hunk(group: dict[str, Any]) -> list[str]:
    lines = [f"-{line}" for line in group["removed"]]
    lines += [f"+{line}" for line in group["added"]]
    shown = [line[:LINE_CHARS] for line in lines[:HUNK_LINES]]
    if len(lines) > HUNK_LINES:
        shown.append(f"… {len(lines) - HUNK_LINES} more line(s)")
    return shown


def _block(path: str, kind: str, group: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": path,
        "kind": kind,
        "line": group["line"],
        "removed": len(group["removed"]),
        "added": len(group["added"]),
        "first_lines": [line.strip() for line in group["removed"][:SAMPLE_LINES]],
        "hunk": _hunk(group),
    }


def check(
    evidence: dict[str, Any] | None, task_text: str | None
) -> dict[str, Any] | None:
    """The deletion and changed blocks no requirement asked for; ``None`` when
    there is none (or the task asks to remove, clean up or rewrite code)."""
    task = (task_text or "").lower()
    if _CLEANUP.search(task):
        return None
    words = task_words(task)
    writes = [
        w
        for w in (evidence or {}).get("workspace_writes") or []
        if isinstance(w, dict)
        and isinstance(w.get("diff"), str)
        and w.get("path")
        and not _LOCK.search(PurePosixPath(str(w["path"])).name)
    ]
    added = _added_text(writes)
    groups = [
        (write["path"], index, group)
        for index, write in enumerate(writes)
        for group in _groups(write["diff"])
    ]
    edited = [_edited(g) for _, _, g in groups]
    blocks: list[dict[str, Any]] = []
    for at, (path, _, group) in enumerate(groups):
        if _names_file(path, task):
            continue
        if _is_deletion(group):
            found = names(group["removed"])
            moved = any(n in added for n in found)
            if found and not moved and not _related(found, task, words):
                blocks.append(_block(path, KIND_DELETED, group))
            continue
        if not group["removed"] or not group["added"] or not _changes_tokens(group):
            continue
        others = set().union(*(e for i, e in enumerate(edited) if i != at))
        own = names(group["removed"]) | names(group["added"])
        if not _related(own, task, words) and not edited[at] & others:
            blocks.append(_block(path, KIND_CHANGED, group))
    if not blocks:
        return None
    for number, block in enumerate(blocks, 1):
        block["id"] = f"S{number}"
        block["key"] = block_key(block)
    return _result(blocks)


def _held_deletion(block: dict[str, Any]) -> bool:
    kind = block.get("kind", KIND_DELETED)
    return kind == KIND_DELETED and int(block.get("removed") or 0) >= HOLD_LINES


def _result(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    big = [b for b in blocks if _held_deletion(b)]
    too_many = len(blocks) > SHOWN
    listed = "; ".join(label(b) for b in blocks[:SHOWN]) + (
        f"; and {len(blocks) - SHOWN} more" if too_many else ""
    )
    held = []
    if big:
        held.append(f"{len(big)} deletion(s) of {HOLD_LINES}+ lines wait for a person")
    if too_many:
        held.append(f"more than {SHOWN} blocks wait for a person")
    return {
        "name": CHECK_NAME,
        "outcome": "pass",
        "blocks": blocks,
        "held": bool(held),
        "observation": (
            f"{len(blocks)} block(s) the task does not ask for: {listed}. "
            "QA accepts or sends back each one"
            + (f"; {'; '.join(held)}" if held else "")
        ),
    }


def label(block: dict[str, Any]) -> str:
    """One block as the review and the send-back name it: id, place and size."""
    where = f"{block['path']}:{block['line']}" if block.get("line") else block["path"]
    if block.get("kind") == KIND_CHANGED:
        size = f"-{block['removed']} +{block['added']} lines changed"
    else:
        size = f"-{block['removed']} lines: {' | '.join(block['first_lines'])}"
    return f"{block.get('id', '?')} {where} ({size})"


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """Why a person decides: unrelated deletions of ``HOLD_LINES`` lines or
    more, or more blocks than QA decides one by one."""
    if not result or not result.get("held"):
        return None
    blocks = result["blocks"]
    big = [b for b in blocks if _held_deletion(b)]
    parts = []
    if big:
        parts.append(
            "deletions the task does not mention: "
            + ", ".join(f"{b['path']} (-{b['removed']})" for b in big[:5])
        )
    if len(blocks) > SHOWN:
        parts.append(f"{len(blocks)} blocks the task does not ask for")
    return "; ".join(parts) or None


def block_key(block: dict[str, Any]) -> str:
    """A block's identity across attempts and verifications: the sha256 the
    platform computes over its path, kind and hunk (all from the daemon's
    diff), never an id a producer gave."""
    parts = [str(block.get("path")), str(block.get("kind") or KIND_DELETED)]
    parts += [str(line) for line in block.get("hunk") or []]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def normalize(result: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every block of a recorded check, with an id, a kind, a hunk and a key.

    A check recorded before blocks carried ids (only deletions, with their
    first lines) gets ids by position and its first lines as a hunk marked
    as a sample, so a review in flight still decides each block: a block
    without an id is never dropped.
    """
    out: list[dict[str, Any]] = []
    blocks = (result or {}).get("blocks") or []
    for number, raw in enumerate([b for b in blocks if isinstance(b, dict)], 1):
        block = {**raw, "id": raw.get("id") or f"S{number}"}
        block.setdefault("kind", KIND_DELETED)
        if not block.get("hunk"):
            sample = [f"-{line}"[:LINE_CHARS] for line in raw.get("first_lines") or []]
            block["hunk"] = [
                *sample,
                f"… first {len(sample)} of {raw.get('removed') or '?'} removed line(s)",
            ]
        block.setdefault("first_lines", [])
        block.setdefault("removed", 0)
        block.setdefault("added", 0)
        block["key"] = block.get("key") or block_key(block)
        out.append(block)
    return out


def decided(result: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The blocks QA decides one by one: the first ``SHOWN``, normalized."""
    return normalize(result)[:SHOWN]


__all__ = [
    "CHECK_NAME",
    "HOLD_AREA",
    "HOLD_LINES",
    "KIND_CHANGED",
    "KIND_DELETED",
    "MIN_LINES",
    "SHOWN",
    "block_key",
    "check",
    "decided",
    "deletion_blocks",
    "hold_reason",
    "label",
    "names",
    "normalize",
    "task_words",
]
