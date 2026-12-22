"""A conflict between two task branches, observed after a delivery (issue #781, point 1).

In sprint 5 of #780 tasks 19 and 20 both edited ``TaskDetails.tsx`` on their
own branches, and the conflict surfaced only at the sprint's integration.
After a delivery lands on its task's branch (``fabrique/task-<id>``, the Git
workflow on), the daemon is asked whether that branch would merge cleanly
with each other task branch of the sprint (``workspace.git.overlap``,
``vscode-daemon/git_overlap.py``: ``git merge-tree --write-tree``, no
worktree, no ref touched). Each conflict is written on both tasks' records
as the System's ``integration`` event, with the files and both commits in
``payload["overlap"]``, rendered with ``board.OVERLAP_PREFIX``: an
observation on branches, never a verdict, so it does not move either task.
Nothing is rebased or merged at that moment (the other task may be running).

Acting on it (point 1): once one of the two tasks is done, the other's next
attempt starts from a worktree into which the daemon merged the done task's
branch (``git_workflow.task_spec``'s ``update_from``, merged by
``workspace.console.prepare``), so the later task builds on the earlier
one's change before it delivers: serialised on purpose, always a merge,
never a rebase (the Mergify and agent-PR studies: detect early, serialise).
What the daemon did is ``record_updates``: a merge with its source and merge
commits, or a conflict with its files and nothing written, as the System's
``integration`` event (``payload["branch_update"]``), once per source commit.
A conflict DevOps was asked to resolve on the task's branch
(``task_branch_resolution``) carries the attempt's note (``resolution``:
the claim and, apart, the daemon's report).

Only when every daemon announces the subject, and in the background: the
check never fails, delays or changes the delivery. The same conflict (the
same other task and files) is written once per task, not after every rework.
A git older than 2.38 answers ``unverifiable``: logged, nothing written. A
merge that is clean but where both branches changed a file (``shared``) is
kept on the conflict's payload only; a clean merge writes nothing.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from models import BacklogItem
from sqlmodel import Session, select

from services.contracts import lock_files, text_codes
from services.tasks import board, task_events
from services.workspace import daemon_liveness, git_workflow, workspace_daemon

logger = logging.getLogger(__name__)

SUBJECT = "workspace.git.overlap"
TIMEOUT_SECONDS = 30.0
# The daemon compares at most this many other branches (``git_overlap.MAX_OTHERS``).
MAX_OTHERS = 50
SHOWN_FILES = 10
# Tasks whose branch never reaches the integration.
_GONE = ("discarded", "cancelled")
# A check running in the background, removed by its own done callback.
_TASKS: set[asyncio.Task] = set()
_QUIET = {name: False for name in task_events.FLAG_NAMES} | {"verdict": None}
# What the daemon did with an ``update_from`` branch that is worth a note.
UPDATED = ("merged", "resolved")
_KEPT = (
    "branch",
    "state",
    "source",
    "parent",
    "commit",
    "files",
    "resolved",
    "resolution",
    "lock_files",
)


def schedule(
    nats_client: Any,
    engine: Any,
    sprint_id: int | None,
    item_id: int,
    evidence: dict[str, Any] | None,
) -> asyncio.Task | None:
    """Start the check for *item_id*'s delivery, or ``None`` when it does not apply."""
    git = (evidence or {}).get("git") or {}
    if sprint_id is None or not (git.get("branch") and git.get("repository")):
        return None
    if daemon_liveness.announces(SUBJECT) is not True:
        return None
    try:
        task = asyncio.get_running_loop().create_task(
            check(nats_client, engine, sprint_id, item_id, git)
        )
    except Exception:  # noqa: BLE001 - The check never touches the delivery.
        logger.warning("Branch overlap check not started for task %s", item_id)
        return None
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


def other_branches(engine: Any, sprint_id: int, item_id: int) -> dict[str, int]:
    """The task branch of every other task of the sprint still headed for it."""
    with Session(engine) as session:
        ids = session.exec(
            select(BacklogItem.id).where(
                BacklogItem.sprint_id == sprint_id,
                BacklogItem.id != item_id,
                BacklogItem.status.not_in(_GONE),  # type: ignore[union-attr]
            )
        ).all()
    return {git_workflow.TASK_BRANCH.format(id=i): i for i in sorted(ids)[:MAX_OTHERS]}


async def check(
    nats_client: Any, engine: Any, sprint_id: int, item_id: int, git: dict[str, Any]
) -> list[int]:
    """Ask the daemon and record each conflict; the ids of the tasks written on."""
    try:
        others = await asyncio.to_thread(other_branches, engine, sprint_id, item_id)
        if not others:
            return []
        reply = await workspace_daemon.daemon_request(
            nats_client,
            SUBJECT,
            {
                "workspace_root": git["repository"],
                "branch": git["branch"],
                "others": list(others),
            },
            TIMEOUT_SECONDS,
        )
        if reply.get("unverifiable"):
            logger.info("Branch overlap unverifiable: %s", reply["unverifiable"])
            return []
        return await asyncio.to_thread(record, engine, item_id, reply, others)
    except Exception as exc:  # noqa: BLE001 - An observation that failed is only logged.
        logger.warning("Branch overlap check failed for task %s: %s", item_id, exc)
        return []


def update_text(entry: dict[str, Any]) -> str:
    """The note on a task about an overlapping branch merged into it, or not."""
    branch, source = entry.get("branch"), str(entry.get("source") or "")[:12]
    said: dict[str, Any] = {"branch": branch, "source": source}
    if entry.get("state") in UPDATED:
        how = ""
        code = "overlap.merged"
        said["commit"] = str(entry.get("commit") or "")[:12]
        if entry.get("state") == "resolved":
            methods = sorted(
                {
                    str(r.get("method"))
                    for r in entry.get("resolved") or []
                    if isinstance(r, dict)
                }
            )
            how = f", its conflict resolved by rule ({', '.join(methods)})"
            code, said["by"] = "overlap.merged_by_rule", ", ".join(methods)
            if methods == ["devops"]:
                role = (entry.get("resolution") or {}).get("resolver") or "DevOps"
                how = (
                    f", its conflict resolved by {role} "
                    "region by region and verified by the daemon"
                )
                code, said["by"] = "overlap.merged_by_role", role
        return text_codes.say(
            code,
            f"{board.OVERLAP_PREFIX}merged {branch} (at {source}) into this task's "
            f"branch before this attempt, as {str(entry.get('commit') or '')[:12]}"
            f"{how}: the done task it overlapped, so this task builds on its change "
            "before it delivers. A merge, never a rebase; observed by the daemon.",
            **said,
        )
    attempt = entry.get("resolution") or {}
    asked = (
        f" DevOps's resolution was {attempt.get('status')}"
        f"{': ' + str(attempt['reason']) if attempt.get('reason') else ''}."
        if attempt
        else ""
    )
    why = lock_files.reason(entry)
    if why:
        asked += f" Not regenerated: {why}."
    files = _files(list(entry.get("files") or []))
    if attempt:
        said["status"] = str(attempt.get("status"))
    return text_codes.say(
        "overlap.unresolved" if attempt else "overlap.conflict",
        f"{board.OVERLAP_PREFIX}merging {branch} (at {source}) into this task's "
        f"branch before this attempt conflicted in "
        f"{files}; the merge was aborted and "
        f"nothing was written.{asked} The sprint's integration will meet the conflict.",
        quote="; ".join(
            filter(None, (files, str(attempt.get("reason") or ""), why or ""))
        ),
        **said,
    )


def _update_seen(session: Session, task_id: int, entry: dict[str, Any]) -> bool:
    for event in task_events.for_task(session, task_id):
        seen = (event.payload or {}).get("branch_update")
        if (
            isinstance(seen, dict)
            and seen.get("branch") == entry.get("branch")
            and seen.get("source") == entry.get("source")
            and seen.get("state") == entry.get("state")
        ):
            return True
    return False


def record_updates(engine: Any, item_id: int | None, prepared: Any) -> list[str]:
    """Write what the daemon did with the task's ``update_from`` branches; the
    branches written about. Never raises: an observation that failed is logged."""
    entries = prepared.get("updated") if isinstance(prepared, dict) else None
    if item_id is None or engine is None or not isinstance(entries, list):
        return []
    written: list[str] = []
    try:
        with Session(engine) as session:
            item = session.get(BacklogItem, item_id)
            for entry in entries:
                if item is None or not isinstance(entry, dict):
                    continue
                if entry.get("state") not in (*UPDATED, "conflict"):
                    continue
                kept = {k: entry[k] for k in _KEPT if k in entry}
                if _update_seen(session, item_id, kept):
                    continue
                task_events.record(
                    session,
                    item,
                    "integration",
                    task_events.SYSTEM,
                    text=update_text(entry),
                    payload={
                        "branch_update": kept
                        | {"observed": True, "subject": "workspace.console.prepare"}
                    },
                    flags=_QUIET,
                )
                written.append(str(entry.get("branch")))
            session.commit()
    except Exception as exc:  # noqa: BLE001 - Never fails the attempt.
        logger.warning("Branch update not recorded for task %s: %s", item_id, exc)
        return []
    return written


def _files(files: list[str]) -> str:
    shown = ", ".join(files[:SHOWN_FILES])
    more = f" and {len(files) - SHOWN_FILES} more" if len(files) > SHOWN_FILES else ""
    return shown + more


def text_for(
    own: int, other: int, other_branch: str, files: list[str], delivered: bool
) -> str:
    """The note on task *own* about its conflict with task *other*."""
    whose = "this task's delivery" if delivered else f"task {other}'s delivery"
    return text_codes.say(
        "overlap.own_delivery" if delivered else "overlap.other_delivery",
        f"{board.OVERLAP_PREFIX}merging this task's branch with task {other}'s "
        f"({other_branch}) would conflict in {_files(files)}. Seen after {whose} "
        "by git merge-tree, with no worktree touched; nothing was merged. The "
        "later of the two should build on the other's change before it delivers.",
        quote=_files(files),
        other=other,
        branch=other_branch,
    )


def _seen(session: Session, task_id: int, other: int, files: list[str]) -> bool:
    for event in task_events.for_task(session, task_id):
        seen = (
            (event.payload or {}).get("overlap")
            if event.event_type == "integration"
            else None
        )
        if (
            isinstance(seen, dict)
            and seen.get("with") == other
            and seen.get("files") == files
        ):
            return True
    return False


def record(
    engine: Any, item_id: int, reply: dict[str, Any], others: dict[str, int]
) -> list[int]:
    """Write each conflict *reply* reports on both tasks; the ids written on."""
    written: list[int] = []
    with Session(engine) as session:
        for result in reply.get("results") or []:
            other = (
                others.get(result.get("branch")) if isinstance(result, dict) else None
            )
            if other is None or result.get("state") != "conflict":
                continue
            files = sorted(str(f) for f in result.get("files") or [])
            observed = {
                "observed": True,
                "subject": SUBJECT,
                "files": files,
                "shared": list(result.get("shared") or []),
                "merge_base": result.get("merge_base"),
                "delivered_task": item_id,
            }
            sides = (
                (
                    item_id,
                    other,
                    result.get("branch"),
                    reply.get("commit"),
                    result.get("commit"),
                    True,
                ),
                (
                    other,
                    item_id,
                    reply.get("branch"),
                    result.get("commit"),
                    reply.get("commit"),
                    False,
                ),
            )
            for own, peer, peer_branch, own_commit, peer_commit, delivered in sides:
                item = session.get(BacklogItem, own)
                if item is None or _seen(session, own, peer, files):
                    continue
                task_events.record(
                    session,
                    item,
                    "integration",
                    task_events.SYSTEM,
                    text=text_for(own, peer, str(peer_branch), files, delivered),
                    payload={
                        "overlap": observed
                        | {
                            "with": peer,
                            "with_branch": peer_branch,
                            "commit": own_commit,
                            "with_commit": peer_commit,
                        }
                    },
                    flags=_QUIET,
                )
                written.append(own)
        session.commit()
    return written
