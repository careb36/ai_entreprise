"""A sprint's integration as a queue, read from the daemon's answer (issue #781).

The daemon (``vscode-daemon/sprint_integration.py``) merges the done tasks'
branches one by one. A branch that conflicts is aborted and skipped, and the
ones after it are still merged, except those that build on it: the request
names each branch's dependencies (``depends_on``, from the backlog's
``depends_on``), and the daemon skips their dependents transitively. Before
a conflict is reported, its deterministic resolvers try it (identical sides,
union of changelog fragments and JSON keys); a merge they resolve whole is
committed and named in ``resolved``.

What is kept on the ``SprintIntegration``: ``conflict`` stays the first
conflict, with its stages (``conflict_resolution`` resolves that one), and
``details`` holds every conflict (``conflicts``: branch, task, files, git's
message), the skipped dependents (``skipped``, with the conflicted branches
they wait for), why a lock file is left to a person (``reason``, issue #1014)
and the deterministic resolutions (``resolved``: per merge, each file, its
method and what was observed of a regenerated lock file). Integrating again (``integration_jobs``) picks the
skipped branches up; the merged ones are already in the branch's history.
"""

from __future__ import annotations

from typing import Any

from models import BacklogItem
from sqlmodel import Session, select

from services.contracts import lock_files

# What each conflict after the first keeps; the first is the row's ``conflict``.
CONFLICT_KEYS = ("branch", "files", "message")
TASK_BRANCH = "fabrique/task-"


def _id(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def depends_on(session: Session, sprint_id: int) -> dict[str, list[str]]:
    """Each of the sprint's task branches and the sprint's branches it builds on."""
    items = session.exec(
        select(BacklogItem).where(BacklogItem.sprint_id == sprint_id)
    ).all()
    ids = {i.id for i in items}
    graph: dict[str, list[str]] = {}
    for item in items:
        deps = {_id(d) for d in item.depends_on or []} & ids
        if deps:
            graph[f"{TASK_BRANCH}{item.id}"] = sorted(f"{TASK_BRANCH}{d}" for d in deps)
    return graph


def conflicts_of(reply: dict[str, Any]) -> list[dict[str, Any]]:
    """Every conflict the daemon reported; an older daemon names only the first."""
    listed = reply.get("conflicts")
    if isinstance(listed, list):
        return [c for c in listed if isinstance(c, dict)]
    first = reply.get("conflict")
    return [first] if isinstance(first, dict) else []


def details(reply: dict[str, Any], task_of: dict[str, Any]) -> dict[str, Any]:
    """The queue's part of the row's ``details``: conflicts, skipped, resolved."""
    skipped = [
        {
            "task_id": task_of.get(s.get("branch")),
            "branch": s.get("branch"),
            "after": [b for b in s.get("after") or [] if isinstance(b, str)],
        }
        for s in reply.get("skipped") or []
        if isinstance(s, dict)
    ]
    resolved = [
        {
            "task_id": task_of.get(r.get("branch")),
            "branch": r.get("branch"),
            "commit": r.get("commit"),
            "files": lock_files.resolved_files(r.get("files")),
        }
        for r in reply.get("resolved") or []
        if isinstance(r, dict)
    ]
    conflicts = [
        {"task_id": task_of.get(c.get("branch"))}
        | {k: c.get(k) for k in CONFLICT_KEYS}
        | ({"lock_files": notes} if (notes := lock_files.notes_of(c)) else {})
        for c in conflicts_of(reply)
    ]
    # A lock file left to a person: the reason they read (issue #1014).
    why = lock_files.reason(conflicts[0]) if conflicts else None
    return {"conflicts": conflicts, "skipped": skipped, "resolved": resolved} | (
        {"reason": why} if why else {}
    )


def task_states(context: dict[str, Any], reply: dict[str, Any]) -> list[dict[str, Any]]:
    """Each done task's part in the integration, at the commits the daemon read."""
    merged = {
        m.get("branch"): m.get("commit")
        for m in reply.get("merged") or []
        if isinstance(m, dict)
    }
    state_of = {b: "merged" for b in merged}
    for key in ("already_merged", "missing", "refused", "not_attempted"):
        state_of.update({b: key for b in reply.get(key) or [] if isinstance(b, str)})
    for entry in reply.get("skipped") or []:
        if isinstance(entry, dict):
            state_of[entry.get("branch")] = "skipped"
    for conflict in conflicts_of(reply):
        state_of[conflict.get("branch")] = "conflict"
    sources = reply.get("sources") if isinstance(reply.get("sources"), dict) else {}
    return [
        {
            **task,
            # Not named by the daemon: the request ended before it.
            "state": state_of.get(task["branch"], "not_attempted"),
            "source_commit": sources.get(task["branch"]),
            "merge_commit": merged.get(task["branch"]),
        }
        for task in context["tasks"]
    ]


__all__ = ["conflicts_of", "depends_on", "details", "task_states"]
