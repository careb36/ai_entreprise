"""Two tasks of a plan that name the same file are ordered, or the file is given to one.

Issue #781, point 1: in sprint 5 of #780 task 19 named 45 pages, among them
``TaskDetails.tsx``, which task 20 owned. Both ran at once, each on its own
branch, and the conflict surfaced only at the sprint's integration. Every
plan passes through ``ordered`` after ``task_size.split_large``: when two
tasks name a common file (``task_size.named_files``, the planner's text read
without a model), ``decide`` chooses, by the rule ``incidental-overlap``:

- **Order** (the shared files are central to both): the later one in plan
  order waits for the earlier one, so it starts from the earlier one's branch
  (``git_workflow.task_spec`` merges a done prerequisite's branch into the
  task's worktree) instead of racing it.
- **Give the files to one task** (one task names at least ``WIDE_MIN_FILES``
  files and the shared ones are at most ``INCIDENTAL_SHARE`` of them: it
  touches them only in passing, as task 19 did): the task for which they are
  the larger share of its work owns them (the earlier on a tie) and the other
  reads them, with no dependency, so the wide task's other files are not
  delayed for one it only touches in passing. The owner's description is
  handed the other's intent for those files (its text, clipped); the other's
  says the files are read-only for it. A given file is no longer the wide
  task's, so a third task naming it is ordered after the owner, never
  raced. Standards: PMBOK Guide's schedule management (a preferential
  dependency the critical path need not carry) and RACI (one accountable
  party, here one writer, per work product).

Two names are the same file when they are equal or the shorter one's folders
and name end the longer one (``TaskDetails.tsx`` and
``frontend/src/pages/TaskDetails.tsx``). A pair already ordered, either way
and through any chain of dependencies, is left alone, so no edge ever closes
a cycle; the edge is added from the latest overlapping task back to the
earliest, so a chain of three tasks on one file gets two edges, not three.

QA's acceptance-test tasks and the changelog task are never touched: their
order is ``acceptance.with_test_tasks``' and ``changelog_order.last``'s. Each
decision is recorded on both tasks' ``overlap`` (per other task, its
position, title and the files, ``decision`` ``order`` or ``assign``, the
``rule``, both ``shares``, and for an assignment the ``owner`` and this
task's ``access``, ``read`` or ``write``) and in a note in the description,
which the sprint keeps. The overlap is what the planner's text names, a
forecast; what the branches really share is observed during the sprint
(``services/loop/branch_overlap.py``), and a read-only file a task edits
anyway meets that check and, at worst, the integration's resolver.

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
# The rule that chooses between ordering two tasks and giving the shared files
# to one of them (``decide``), recorded on every decision.
RULE = "incidental-overlap"
# A task naming at least this many files, of which the shared ones are at most
# this share, touches them only as part of a wider change (incidental).
WIDE_MIN_FILES = 4
INCIDENTAL_SHARE = 0.25
# What the owner's note quotes of the other task's description.
HANDED_CHARS = 300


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
    return (
        f"\n\nOrdered by the platform after task {position + 1} "
        f"({str(earlier.get('title') or '')[:80]!r}): both name {_shown(files)}. "
        "Its changes to these files are on this task's branch when it starts; "
        "edit on top of them, never over them."
    )


def _shown(files: list[str]) -> str:
    more = f" and {len(files) - SHOWN_FILES} more" if len(files) > SHOWN_FILES else ""
    return ", ".join(files[:SHOWN_FILES]) + more


def _read_only_note(owner: dict[str, Any], position: int, files: list[str]) -> str:
    return (
        f"\n\nGiven by the platform to task {position + 1} "
        f"({str(owner.get('title') or '')[:80]!r}): {_shown(files)}. This task "
        "names them only as part of a wider change, so it reads them and does "
        "not edit them: that task owns them in this sprint and makes this "
        f"task's change there too (rule {RULE}: one writer per file)."
    )


def _intent(task: dict[str, Any]) -> str:
    return " ".join(str(task.get("description") or "").split())[:HANDED_CHARS]


def _owner_note(other: dict[str, Any], position: int, files: list[str]) -> str:
    intent = _intent(other)
    return (
        f"\n\nGiven to this task by the platform: task {position + 1} "
        f"({str(other.get('title') or '')[:80]!r}) also names {_shown(files)} as "
        "part of a wider change and leaves them to this task. Make its change "
        f"to these files here too, as it describes it: {intent!r} "
        f"(rule {RULE}: one writer per file)."
    )


def decide(
    later_count: int, later_shared: int, earlier_count: int, earlier_shared: int
) -> dict[str, Any]:
    """Order the two tasks, or give the shared files to one of them.

    Rule ``incidental-overlap``: a task touches the shared files incidentally
    when it names at least ``WIDE_MIN_FILES`` files and the shared ones are at
    most ``INCIDENTAL_SHARE`` of them (sprint 5: widths on 45 pages, one of
    them the page another task restructured). Then serialising the two would
    delay that task's every other file for one it only touches in passing, a
    preferential dependency the critical path need not carry (PMBOK Guide,
    schedule management); instead the files go to one task, a single writer
    (PMBOK's RACI: one accountable party per work product), the one for which
    they are the larger share of its work, the earlier on a tie, and the other
    reads them. Otherwise the shared files are central to both and the later
    task waits for the earlier one."""
    later_share = later_shared / later_count if later_count else 0.0
    earlier_share = earlier_shared / earlier_count if earlier_count else 0.0

    def incidental(count: int, share: float) -> bool:
        return count >= WIDE_MIN_FILES and share <= INCIDENTAL_SHARE

    shares = {"later": round(later_share, 3), "earlier": round(earlier_share, 3)}
    if not (
        incidental(later_count, later_share) or incidental(earlier_count, earlier_share)
    ):
        return {"decision": "order", "rule": RULE, "shares": shares}
    owner = "later" if later_share > earlier_share else "earlier"
    return {"decision": "assign", "owner": owner, "rule": RULE, "shares": shares}


def _entry(tasks, own: int, other: int, files: list[str], decided, **extra):
    """The decision as task *own* records it; ``shares`` from its side."""
    mine, theirs = ("later", "earlier") if own > other else ("earlier", "later")
    return {
        "with": other,
        "with_title": str(tasks[other].get("title") or "")[:80],
        "files": files[:SHOWN_FILES],
        "files_shared": len(files),
        "decision": decided["decision"],
        "rule": decided["rule"],
        "shares": {"this": decided["shares"][mine], "other": decided["shares"][theirs]},
        **extra,
    }


def ordered(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*tasks* (``depends_on`` by position) with each pair that shares a named
    file, and is not already ordered, either ordered (the later waits for the
    earlier) or given to one task (``decide``); each decision recorded on both
    sides' ``overlap`` and in a note."""
    count = len(tasks)
    named = [
        named_files(f"{t.get('title', '')}\n{t.get('description', '')}")
        if _ordered_task(t)
        else []
        for t in tasks
    ]
    # What each task still writes: a file given to another task is left out.
    files = [list(f) for f in named]
    graph = [_deps(t, count, i) for i, t in enumerate(tasks)]
    added: dict[int, list[dict[str, Any]]] = {}
    notes: dict[int, list[str]] = {}
    handed: dict[int, set[tuple]] = {}
    for later in range(count):
        for earlier in range(later - 1, -1, -1):
            if not files[later] or not files[earlier]:
                continue
            shared = shared_files(files[later], files[earlier])
            if not shared:
                continue
            if _reaches(graph, later, earlier) or _reaches(graph, earlier, later):
                continue
            theirs = shared_files(files[earlier], files[later])
            decided = decide(
                len(named[later]), len(shared), len(named[earlier]), len(theirs)
            )
            if decided["decision"] == "order":
                graph[later].append(earlier)
                added.setdefault(later, []).append(
                    _entry(tasks, later, earlier, shared, decided)
                )
                notes.setdefault(later, []).append(
                    _note(tasks[earlier], earlier, shared)
                )
                continue
            owner, other = (
                (later, earlier) if decided["owner"] == "later" else (earlier, later)
            )
            given = shared if other == later else theirs
            kept = shared if owner == later else theirs
            files[other] = [f for f in files[other] if f not in given]
            added.setdefault(other, []).append(
                _entry(tasks, other, owner, given, decided, owner=owner, access="read")
            )
            notes.setdefault(other, []).append(
                _read_only_note(tasks[owner], owner, given)
            )
            added.setdefault(owner, []).append(
                _entry(tasks, owner, other, kept, decided, owner=owner, access="write")
            )
            # Split parts quote one task's text: the same intent is handed once.
            intent = (tuple(kept), _intent(tasks[other]))
            if intent not in handed.setdefault(owner, set()):
                handed[owner].add(intent)
                notes.setdefault(owner, []).append(
                    _owner_note(tasks[other], other, kept)
                )
    if not added:
        return tasks
    result = []
    for i, task in enumerate(tasks):
        overlaps = added.get(i)
        if not overlaps:
            result.append(task)
            continue
        waits = [o["with"] for o in overlaps if o["decision"] == "order"]
        result.append(
            {
                **task,
                "depends_on": list(
                    dict.fromkeys([*(task.get("depends_on") or []), *waits])
                ),
                "description": clip_description(
                    str(task.get("description", "")) + "".join(notes.get(i, []))
                ),
                "overlap": overlaps,
            }
        )
    return result
