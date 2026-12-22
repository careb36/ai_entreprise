"""An ``update_from`` conflict resolved on the task's own branch, verified by the daemon (issue #781, point 1).

When a task's next attempt is prepared, the daemon merges into its worktree
the branches of the done tasks it was observed to overlap
(``git_workflow.task_spec``'s ``update_from``, ``vscode-daemon/git_overlap``),
so the later task builds on the earlier one's change before it delivers.
Identical sides, changelog fragments, JSON keys and a verified ``git rerere``
replay are resolved there by rule (``git_auto_resolve``). A merge neither can
make used to be aborted and left to the sprint's integration.

Now, as at the integration (``release/conflict_resolution``), the team's
DevOps agent is asked to resolve the first such conflict region by region:
the daemon sends its ``stages`` (base, ours, theirs and the diff3 regions,
at the worktree's final ``HEAD``), the prompt and the reading of the answer
are the integration's (``contracts/conflict_prompt``, with ``TASK_SIDES``:
OURS is this task's branch, THEIRS the done task's), and the daemon's
``workspace.git.resolve`` starts the merge again on ``fabrique/task-<id>``
and commits only when every check holds (no marker, it parses, the text
outside the regions is git's merge, no test lost, every line either side
added kept); otherwise nothing is written. DevOps's answer is a claim; the
daemon's report is the observation, kept apart (``claim``, ``observed``).
A refusal, an unusable answer, named drops (``needs_person``) or a failed
check leave the conflict to the integration, as before. Always a merge,
never a rebase. A committed resolution is recorded by ``git rerere``, so
the integration replays it when it meets the same hunk.

Asked only when every daemon announces ``workspace.git.resolve`` with the
``task_branch`` feature, in the worktree the Developer's tools use (git's own
pointer, ``private_git: false``), before the attempt's first turn. Once per
done task's commit (a refusal is not asked again until that branch changes),
at most ``MAX_PER_TASK`` times per task. The note goes on the task's timeline
with the System's ``integration`` event (``branch_overlap.record_updates``,
``payload["branch_update"]["resolution"]``). The stages never reach the
run's evidence. A dependency lock file is never put to DevOps: the daemon
regenerates it after the other files (``lock_files``, issue #1014) or says
why not. Never raises: the attempt runs as before.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from config import settings
from llm_proxy_client import LLMProxyClient
from models import Agent, BacklogItem, Company, Procedure
from sqlmodel import Session, select

from services.contracts import conflict_prompt, lock_files, roles
from services.models import company_models
from services.tasks import task_events
from services.workspace import daemon_liveness, sandbox

logger = logging.getLogger(__name__)

SUBJECT = "workspace.git.resolve"
FEATURE = "task_branch"
MAX_PER_TASK = 3
RESOLVE_TIMEOUT_SECONDS = 120.0
DEVOPS_TIMEOUT_SECONDS = 180.0
DEVOPS_MAX_TOKENS = 8000
_TASK_BRANCH = re.compile(r"^fabrique/task-(\d{1,12})$")

Request = Callable[[str, dict[str, Any], float], dict[str, Any]]
Ask = Callable[[int, str, str | None, str], str]


def _ask(company_id: int, model: str, system: str | None, prompt: str) -> str:
    client = LLMProxyClient(settings.LLM_PROXY_URL)
    client.timeout = DEVOPS_TIMEOUT_SECONDS
    client.company_id = company_id
    messages = [{"role": "user", "content": prompt}]
    if system:
        messages.insert(0, {"role": "system", "content": system})
    result = client.chat(
        messages=messages, model=model, role=roles.DEVOPS, max_tokens=DEVOPS_MAX_TOKENS
    )
    if not isinstance(result, dict) or result.get("error"):
        raise RuntimeError(f"the model call failed: {result!r}"[:300])
    choices = result.get("choices") or [{}]
    return str(((choices[0] or {}).get("message") or {}).get("content") or "")


def _resolutions(session: Session, item_id: int) -> list[dict[str, Any]]:
    """The ``branch_update`` notes on the task that carry a resolution attempt."""
    return [
        seen
        for event in task_events.for_task(session, item_id)
        if isinstance(seen := (event.payload or {}).get("branch_update"), dict)
        and isinstance(seen.get("resolution"), dict)
    ]


def _context(
    session: Session, company_id: int, item_id: int, entry: dict[str, Any]
) -> dict[str, Any] | None:
    """What the prompt needs, or ``None`` when nothing is to be asked."""
    earlier = _resolutions(session, item_id)
    if len(earlier) >= MAX_PER_TASK or any(
        e.get("branch") == entry.get("branch")
        and e.get("source") == entry.get("source")
        for e in earlier
    ):
        return None
    agent = session.exec(
        select(Agent).where(Agent.company_id == company_id, Agent.role == roles.DEVOPS)
    ).first()
    if agent is None:
        return None
    model = company_models.resolve(session, company_id, roles.DEVOPS, agent.model or "")
    in_force = list(
        session.exec(
            select(Procedure)
            .where(
                Procedure.company_id == company_id,
                Procedure.status == "active",
                Procedure.role == roles.CONFLICT_RESOLVER,
            )
            .order_by(Procedure.id)  # type: ignore[arg-type]
        ).all()
    )
    found = _TASK_BRANCH.match(str(entry.get("branch") or ""))
    tasks = []
    for task_id in (item_id, int(found.group(1)) if found else None):
        item = session.get(BacklogItem, task_id) if task_id is not None else None
        if item is not None:
            tasks.append({"task_id": item.id, "title": item.title})
    return {
        "model": model,
        "system": agent.system_prompt,
        "procedures": conflict_prompt.procedures_text(in_force),
        "in_force": [{"id": p.id, "version": p.version} for p in in_force],
        "tasks": tasks,
        "sandbox": sandbox.request_for(session.get(Company, company_id)),
    }


def _attempt(
    request: Request,
    ask: Ask,
    company_id: int,
    prepared: dict[str, Any],
    entry: dict[str, Any],
    stages: list[dict[str, Any]],
    known: dict[str, Any],
) -> dict[str, Any]:
    """Ask DevOps, then the daemon; the note, its status ``committed`` only with the daemon's commit."""
    conflict = {
        "branch": entry["branch"],
        "files": entry.get("files"),
        "stages": stages,
    }
    note: dict[str, Any] = {
        "resolver": f"DevOps ({known['model']})",
        **({"procedures": known["in_force"]} if known["in_force"] else {}),
    }
    prompt = conflict_prompt.prompt_for(
        conflict, known["tasks"], known["procedures"], conflict_prompt.TASK_SIDES
    )
    try:
        answer = ask(company_id, known["model"], known["system"], prompt)
    except Exception as exc:  # noqa: BLE001 - The integration meets the conflict.
        return {**note, "status": "failed", "reason": str(exc)[:300]}
    files, why = conflict_prompt.parse(answer, stages)
    if why:
        status = "refused" if why.startswith("the resolver refused") else "unusable"
        return {**note, "status": status, "reason": why}
    note["claim"] = conflict_prompt.claim_of(files)
    payload = {
        "workspace_root": prepared["worktree"],
        "branch": prepared["branch"],
        "merge": entry["branch"],
        "files": files,
        "resolver": note["resolver"],
    }
    timeout = RESOLVE_TIMEOUT_SECONDS
    if lock_files.waits(entry):  # The daemon regenerates it afterwards (issue #1014).
        payload["lock_files"] = sandbox.lock_files_request(known["sandbox"])
        timeout += sandbox.lock_files_wait()
    try:
        report = request(SUBJECT, payload, timeout)
    except Exception as exc:  # noqa: BLE001 - A daemon that cannot resolve leaves it as it was.
        reason = str(getattr(exc, "message", "") or exc)[:300]
        return {**note, "status": "failed", "reason": reason}
    return {
        **note,
        "status": conflict_prompt.status_of(report),
        "observed": conflict_prompt.observed_of(report),
    }


def resolve_updates(
    engine: Any,
    company_id: int | None,
    item_id: int | None,
    prepared: Any,
    request: Request,
    ask: Ask | None = None,
) -> Any:
    """*prepared* with its first ``update_from`` conflict resolved by DevOps
    when the daemon verified and committed it (the entry then ``resolved``,
    method ``devops``, and ``head`` the merge commit), or carrying the
    attempt's note (``resolution``) when not; the stages removed either way."""
    updated = prepared.get("updated") if isinstance(prepared, dict) else None
    if not isinstance(updated, list):
        return prepared
    entries = [dict(u) if isinstance(u, dict) else u for u in updated]
    prepared = {**prepared, "updated": entries}
    first = next(
        (
            e
            for e in entries
            if isinstance(e, dict) and e.get("state") == "conflict" and e.get("stages")
        ),
        None,
    )
    stages = first.get("stages") if first is not None else None
    for entry in entries:
        if isinstance(entry, dict):
            entry.pop("stages", None)
    if first is None or company_id is None or item_id is None or engine is None:
        return prepared
    if (
        not prepared.get("ok")
        or not prepared.get("worktree")
        or not prepared.get("branch")
    ):
        return prepared
    if daemon_liveness.announces(SUBJECT, FEATURE) is not True:
        return prepared
    if not conflict_prompt.resolvable({**first, "stages": stages}):
        return prepared
    try:
        with Session(engine) as session:
            known = _context(session, company_id, item_id, first)
        if known is None:
            return prepared
        note = _attempt(
            request, ask or _ask, company_id, prepared, first, stages, known
        )
    except Exception as exc:  # noqa: BLE001 - Never fails the attempt.
        logger.warning("Update conflict not resolved for task %s: %s", item_id, exc)
        return prepared
    first["resolution"] = note
    commit = (note.get("observed") or {}).get("commit")
    if note["status"] == "committed" and commit:
        first.update(
            state="resolved",
            commit=commit,
            resolved=[
                {"path": f["path"], "method": "devops"}
                for f in (note.get("claim") or {}).get("files") or []
            ],
        )
        first.pop("head_unchanged", None)
        prepared["head"] = commit
    return prepared


__all__ = ["FEATURE", "MAX_PER_TASK", "SUBJECT", "resolve_updates"]
