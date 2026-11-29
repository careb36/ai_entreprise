"""Two tasks of a plan that name the same file run one after the other.

Issue #781, point 1: in sprint 5 of #780 task 19 named 45 pages, among them
``TaskDetails.tsx``, which task 20 owned. Both ran at once, each on its own
branch, and the conflict surfaced only at the sprint's integration. Every
plan passes through ``ordered`` after ``task_size.split_large``: when two
tasks name a common file (``task_size.named_files``, the planner's text read
without a model), the later one in plan order waits for the earlier one, so
it starts from the earlier one's branch (``git_workflow.task_spec`` merges a
done prerequisite's branch into the task's worktree) instead of racing it.

Two names are the same file when they are equal or the shorter one's folders
and name end the longer one (``TaskDetails.tsx`` and
``frontend/src/pages/TaskDetails.tsx``). A pair already ordered, either way
and through any chain of dependencies, is left alone, so no edge ever closes
a cycle; the edge is added from the latest overlapping task back to the
earliest, so a chain of three tasks on one file gets two edges, not three.

QA's acceptance-test tasks and the changelog task are never touched: their
order is ``acceptance.with_test_tasks``' and ``changelog_order.last``'s. A
task that gets an edge carries ``overlap`` (per earlier task, its position,
its title and the files they share) and a note in its description naming the
files to build on. The overlap is what the planner's text names, a forecast;
what the branches really share is observed during the sprint
(``services/loop/branch_overlap.py``).

Pure: no database, no I/O; ``depends_on`` by position.
"""

from __future__ import annotations

from typing import Any

from services.contracts.task_text import clip_description
from services.evidence import acceptance
from services.planning import changelog_order
from services.planning.task_size import named_files

# Files listed in the note and on ``overlap``; the edge is added whatever the count.
SHOWN_FILES = 10


def _parts(path: str) -> tuple[str, ...]:
    return tuple(p for p in path.lower().split("/") if p)


def _same(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return bool(short) and long[len(long) - len(short) :] == short


def shared_files(first: list[str], second: list[str]) -> list[str]:
    """The names in *first* that name a file *second* names, as *first* says them."""
    others = [_parts(p) for p in second]
    return [p for p in first if any(_same(_parts(p), o) for o in others)]


def _ordered_task(task: dict[str, Any]) -> bool:
    return not acceptance.is_acceptance_task(task) and not (
        changelog_order.is_changelog_task(task)
    )


def _deps(task: dict[str, Any], count: int, own: int) -> list[int]:
    return [
        d
        for d in task.get("depends_on") or []
        if isinstance(d, int) and 0 <= d < count and d != own
    ]


def _reaches(graph: list[list[int]], start: int, target: int) -> bool:
    """*start* waits for *target*, directly or through other tasks."""
    seen, stack = set(), [start]
    while stack:
        node = stack.pop()
        if node == target:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(graph[node])
    return False


def _note(earlier: dict[str, Any], position: int, files: list[str]) -> str:
    shown = ", ".join(files[:SHOWN_FILES])
    more = f" and {len(files) - SHOWN_FILES} more" if len(files) > SHOWN_FILES else ""
    return (
        f"\n\nOrdered by the platform after task {position + 1} "
        f"({str(earlier.get('title') or '')[:80]!r}): both name {shown}{more}. "
        "Its changes to these files are on this task's branch when it starts; "
        "edit on top of them, never over them."
    )


def ordered(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*tasks* (``depends_on`` by position) with each task waiting for the
    earlier tasks it shares a named file with, unless already ordered."""
    count = len(tasks)
    files = [
        named_files(f"{t.get('title', '')}\n{t.get('description', '')}")
        if _ordered_task(t)
        else []
        for t in tasks
    ]
    graph = [_deps(t, count, i) for i, t in enumerate(tasks)]
    added: dict[int, list[dict[str, Any]]] = {}
    for later in range(count):
        if not files[later]:
            continue
        for earlier in range(later - 1, -1, -1):
            shared = (
                shared_files(files[later], files[earlier]) if files[earlier] else []
            )
            if not shared:
                continue
            if _reaches(graph, later, earlier) or _reaches(graph, earlier, later):
                continue
            graph[later].append(earlier)
            added.setdefault(later, []).append(
                {
                    "with": earlier,
                    "with_title": str(tasks[earlier].get("title") or "")[:80],
                    "files": shared[:SHOWN_FILES],
                    "files_shared": len(shared),
                }
            )
    if not added:
        return tasks
    result = []
    for i, task in enumerate(tasks):
        overlaps = added.get(i)
        if not overlaps:
            result.append(task)
            continue
        notes = "".join(
            _note(tasks[o["with"]], o["with"], shared_files(files[i], files[o["with"]]))
            for o in overlaps
        )
        result.append(
            {
                **task,
                "depends_on": list(
                    dict.fromkeys(
                        [
                            *(task.get("depends_on") or []),
                            *(o["with"] for o in overlaps),
                        ]
                    )
                ),
                "description": clip_description(
                    str(task.get("description", "")) + notes
                ),
                "overlap": overlaps,
            }
        )
    return result
