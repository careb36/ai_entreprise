"""A task too large for one delivery, split by area before a sprint starts.

Issue #782, point 6: in sprint 5 of #780 one task named 45 pages, and the
long replies it took were where the deliveries were cut off. Every plan
(from a prompt, self-improvement, from a specification, a fallback) passes
through ``split_large`` last. A task whose title and description name more
than ``MAX_FILES`` distinct file paths becomes several parts, by area: the
paths sorted by folder, cut at a folder where they can be, each part naming
only its own files. The count is what the planner's text names, read here
without a model; a planner's word on a task's size is never read.

Positions in ``depends_on`` are remapped: a part keeps what the task waited
for and waits for the part before it (the later parts see the earlier ones'
files), and a task that waited for the split one waits for every part, so
``changelog_order.last`` still holds. ``start_sprint`` refuses more tasks
than the scope allows, so a split never makes the plan longer than
*item_limit*: with no room left, the task is kept whole with ``oversized``
(the count and the limit) and a note asking for small edits. QA's acceptance
test tasks and the changelog task are never split.
"""

from __future__ import annotations

import math
import posixpath
import re
from typing import Any

from services.contracts.task_text import clip_description
from services.evidence import acceptance
from services.planning import changelog_order

# More named files than this in one task is split (task 19 named 45).
MAX_FILES = 8
TITLE_LIMIT = 80

NOTE = (
    "\n\n## Task size\n"
    f"Keep each task to at most {MAX_FILES} files. When a change touches more, "
    "split it into tasks by area (one folder or module each) and name the "
    "files each task changes. The platform splits a task that names more "
    "files than that by folder."
)

# A path with a folder and an extension, or a bare file name with a common
# extension; never a URL, a version (``1.2``) or an abbreviation (``e.g.``).
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_WITH_FOLDER = re.compile(
    r"(?<![\w./-])(?:\.{0,2}/)?[\w@.-]+(?:/[\w@.-]+)+\.[A-Za-z][A-Za-z0-9]{0,7}(?![\w/])"
)
_BARE_EXTENSIONS = (
    "py|pyi|ipynb|ts|tsx|js|jsx|mjs|cjs|vue|svelte|css|scss|html|md|rst|json|"
    "yaml|yml|toml|ini|cfg|sql|sh|ps1|go|rs|java|kt|rb|php|cs|c|h|cpp|hpp|swift|"
    "csv|parquet|txt|lock|dockerfile"
)
_BARE = re.compile(
    rf"(?<![\w./-])[\w@-]+(?:\.[\w-]+)*\.(?:{_BARE_EXTENSIONS})(?![\w/])", re.IGNORECASE
)


def named_files(text: str) -> list[str]:
    """The distinct file paths *text* names, in the order first named."""
    clean = _URL.sub(" ", str(text or ""))
    found: list[str] = []
    for pattern in (_WITH_FOLDER, _BARE):
        for match in pattern.finditer(clean):
            path = match.group(0).rstrip(".")
            while path.startswith("./"):
                path = path[2:]
            path = path.lstrip("/")
            found.append(path)
    return list(dict.fromkeys(found))


def _files_of(task: dict[str, Any]) -> list[str]:
    return named_files(f"{task.get('title', '')}\n{task.get('description', '')}")


def _splittable(task: dict[str, Any]) -> bool:
    return not acceptance.is_acceptance_task(task) and not (
        changelog_order.is_changelog_task(task)
    )


def _areas(paths: list[str]) -> list[list[str]]:
    """*paths* grouped by folder, the folders and the files in each sorted."""
    by_folder: dict[str, list[str]] = {}
    for path in sorted(paths, key=lambda p: (posixpath.dirname(p), p)):
        by_folder.setdefault(posixpath.dirname(path), []).append(path)
    return list(by_folder.values())


def parts_of(paths: list[str], count: int) -> list[list[str]]:
    """*paths* in at most *count* parts by area: whole folders where they fit
    in a part of ``ceil(len/count)`` files, a large folder cut in pieces of
    that size; plain cuts of the sorted list when packing needs more parts."""
    size = math.ceil(len(paths) / count)
    units = [
        folder[i : i + size]
        for folder in _areas(paths)
        for i in range(0, len(folder), size)
    ]
    parts: list[list[str]] = []
    for unit in units:
        if parts and len(parts[-1]) + len(unit) <= size:
            parts[-1].extend(unit)
        else:
            parts.append(list(unit))
    if len(parts) <= count:
        return parts
    flat = [p for folder in _areas(paths) for p in folder]
    return [flat[i : i + size] for i in range(0, len(flat), size)]


def _area_label(files: list[str]) -> str:
    """The folder *files* share, at most 40 characters."""
    folders = sorted({posixpath.dirname(f) for f in files})
    if folders == [""]:
        return "root"
    common = posixpath.commonpath(folders) if all(folders) else ""
    return (common or "several folders")[-40:]


def _part(task: dict[str, Any], files: list[str], index: int, total: int, named: int):
    label = _area_label(files)
    suffix = f" ({index}/{total}: {label})"
    title = str(task.get("title", ""))
    note = (
        f"\n\nPart {index} of {total} of this task, split by the platform: it "
        f"names {named} files, more than the {MAX_FILES} one delivery should "
        f"change. In this part change only these files: {', '.join(files)}. "
        "The other parts change the rest; send small edits, not whole files."
    )
    return {
        **task,
        "title": (title[: max(0, TITLE_LIMIT - len(suffix))] + suffix)[:TITLE_LIMIT],
        "description": clip_description(str(task.get("description", "")) + note),
        "split_from": {
            "title": title,
            "part": index,
            "parts": total,
            "files_named": named,
            "files": files,
        },
    }


def _oversized(task: dict[str, Any], named: int) -> dict[str, Any]:
    note = (
        f"\n\nThis task names {named} files, more than the {MAX_FILES} one "
        "delivery should change, and the sprint has no room to split it: "
        "deliver it as several small edits, a few files at a time, never "
        "whole-file rewrites."
    )
    return {
        **task,
        "description": clip_description(str(task.get("description", "")) + note),
        "oversized": {"files_named": named, "limit": MAX_FILES},
    }


def split_large(tasks: list[dict[str, Any]], item_limit: int) -> list[dict[str, Any]]:
    """*tasks* (``depends_on`` by position) with each task naming more than
    ``MAX_FILES`` files split by area, within *item_limit* tasks in all."""
    room = max(0, item_limit - len(tasks))
    expanded: list[list[dict[str, Any]]] = []
    for task in tasks:
        files = _files_of(task) if _splittable(task) else []
        if len(files) <= MAX_FILES:
            expanded.append([task])
            continue
        count = min(math.ceil(len(files) / MAX_FILES), room + 1)
        if count < 2:
            expanded.append([_oversized(task, len(files))])
            continue
        parts = parts_of(files, count)
        room -= len(parts) - 1
        expanded.append(
            [_part(task, p, i, len(parts), len(files)) for i, p in enumerate(parts, 1)]
        )
    if all(len(group) == 1 for group in expanded):
        return [group[0] for group in expanded]
    first: list[int] = []
    position = 0
    for group in expanded:
        first.append(position)
        position += len(group)
    result: list[dict[str, Any]] = []
    for old, group in enumerate(expanded):
        waits = [
            p
            for d in group[0].get("depends_on") or []
            if isinstance(d, int) and 0 <= d < len(expanded) and d != old
            for p in range(first[d], first[d] + len(expanded[d]))
        ]
        for i, task in enumerate(group):
            previous = [first[old] + i - 1] if i else []
            result.append({**task, "depends_on": list(dict.fromkeys(waits + previous))})
    return result
