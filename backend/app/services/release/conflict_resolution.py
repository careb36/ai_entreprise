"""A sprint conflict resolved by the DevOps agent, verified by the daemon (issue #781).

When a sprint's integration records a conflict the daemon could not resolve
by rule, the team's DevOps agent is asked to resolve the first one (the row's
``conflict``; the others are in ``details["conflicts"]`` and come first in
turn once it is merged), region by region: for each conflict region of each
conflicted file it reads ours (what the sprint branch holds), the merge base
and theirs (the task branch being merged), with a few lines around it, and
answers with the text that region becomes, or refuses. Its answer is a claim.
The daemon (``workspace.git.resolve``) starts the merge again, puts each
region's text in place (the rest of each file stays git's merge, byte for
byte) and commits only when no marker is left, each file parses and every
line both branches added is still there; otherwise nothing is written.

What happened is kept on the integration, ``details["resolutions"]``: who
resolved, the files, what the resolver proposed (``claim``: each region's
text and the lines it names as dropped, with its reasons) and, apart, the
daemon's report (``observed``: per file the checks, the lines lost, whether
the text outside the regions is git's merge, the tests kept) and the commit.
A refusal, a failed call or a failed check leaves the conflict waiting for a
person as before. Dropping either side's work is a person's decision: the
resolver may name a line it drops and why, and when the daemon observes that
every lost line was named and every other check holds, the attempt is
``needs_person``: nothing is committed and a person sees the proposal beside
the checks. A committed resolution is followed by the integration again
(``integration_jobs``), which runs the whole suite on the result; publishing
still waits for a person to merge.

The company's active procedures for resolving conflicts (role
``roles.CONFLICT_RESOLVER``, written by a Manager or proposed by the
ScrumMaster) open the prompt, and the note names the ones in force
(``procedures``: id and version). The procedure round keeps or reverts each
on the conflict metrics (``loop/worker/resolver_round``), never on DevOps's
word.

The prompt, the reading of the answer and the note's claim and observed
parts are pure, in ``services/contracts/conflict_prompt.py``: the loop asks
DevOps the same way when a task is brought up to date with a done task's
branch and git conflicts (``loop/task_branch_resolution``).

At most ``MAX_PER_SPRINT`` resolutions are attempted per sprint, so a
resolver that keeps failing cannot loop. Without a DevOps agent, or a
conflict report without regions (an older daemon, a file left out for size),
nothing is attempted. A dependency lock file is never put to DevOps: the
daemon regenerates it once the other files' answer passed (``lock_files``,
issue #1014), or the conflict waits for a person without DevOps being asked.
"""

from __future__ import annotations

import asyncio
from typing import Any

from config import settings
from llm_proxy_client import LLMProxyClient
from logging_config import setup_logger
from models import Agent, Company, Procedure
from models.integration import SprintIntegration
from sqlmodel import Session, select

from services.contracts import lock_files, roles
from services.contracts.conflict_prompt import (
    CLAIM_MAX_CHARS,
    claim_of,
    observed_of,
    parse,
    procedures_text,
    prompt_for,
    resolvable,
    status_of,
)
from services.models import company_models
from services.workspace import sandbox, workspace_daemon

logger = setup_logger(__name__)

MAX_PER_SPRINT = 3
REQUESTED_BY = "system:conflict_resolution"
RESOLVE_TIMEOUT_SECONDS = 120.0
DEVOPS_TIMEOUT_SECONDS = 180.0
DEVOPS_MAX_TOKENS = 8000


def resolver_procedures(session: Session, company_id: int) -> list[Procedure]:
    """The company's active procedures for resolving merge conflicts, oldest first."""
    return list(
        session.exec(
            select(Procedure)
            .where(
                Procedure.company_id == company_id,
                Procedure.status == "active",
                Procedure.role == roles.CONFLICT_RESOLVER,
            )
            .order_by(Procedure.id)
        ).all()
    )


def lock_files_part(
    session: Session, company_id: int, conflict: dict[str, Any] | None
) -> tuple[dict[str, Any], float]:
    """What a ``workspace.git.resolve`` request adds when a lock file waits for
    the other files (issue #1014), and how long the daemon may then take."""
    if not lock_files.waits(conflict):
        return {}, RESOLVE_TIMEOUT_SECONDS
    box = sandbox.request_for(session.get(Company, company_id))
    return (
        {"lock_files": sandbox.lock_files_request(box)},
        RESOLVE_TIMEOUT_SECONDS + sandbox.lock_files_wait(),
    )


def _devops(session: Session, company_id: int) -> tuple[Agent | None, str]:
    agent = session.exec(
        select(Agent).where(Agent.company_id == company_id, Agent.role == roles.DEVOPS)
    ).first()
    if agent is None:
        return None, ""
    return agent, company_models.resolve(
        session, company_id, roles.DEVOPS, agent.model or ""
    )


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


def attempts(session: Session, sprint_id: int) -> int:
    """Resolutions already attempted for the sprint, across its integrations."""
    rows = session.exec(
        select(SprintIntegration).where(SprintIntegration.sprint_id == sprint_id)
    ).all()
    return sum(len((r.details or {}).get("resolutions") or []) for r in rows)


def _keep(engine: Any, row_id: int, note: dict[str, Any]) -> dict[str, Any]:
    with Session(engine) as session:
        row = session.get(SprintIntegration, row_id)
        if row is not None:
            details = dict(row.details or {})
            details["resolutions"] = [*(details.get("resolutions") or []), note]
            row.details = details
            session.add(row)
            session.commit()
    return note


async def resolve(nats_client: Any, engine: Any, row_id: int) -> dict[str, Any] | None:
    """Ask DevOps to resolve the integration's conflict and the daemon to verify it.

    ``None`` when nothing was attempted (no conflict with regions, no DevOps
    agent, the sprint's attempts used up); otherwise the note kept on the
    row, whose ``status`` is ``committed`` only when the daemon committed it.
    """
    with Session(engine) as session:
        row = session.get(SprintIntegration, row_id)
        if row is None or row.status != "conflict" or not resolvable(row.conflict):
            return None
        if attempts(session, row.sprint_id) >= MAX_PER_SPRINT:
            return None
        agent, model = _devops(session, row.company_id)
        if agent is None:
            return None
        conflict, company_id = dict(row.conflict or {}), row.company_id
        in_force = resolver_procedures(session, company_id)
        prompt = prompt_for(conflict, row.tasks, procedures_text(in_force))
        procedures = [{"id": p.id, "version": p.version} for p in in_force]
        locks, timeout = lock_files_part(session, company_id, conflict)
        spec_base = {"workspace_root": row.repository, "branch": row.branch, **locks}
        system = agent.system_prompt
    note: dict[str, Any] = {
        "resolver": f"DevOps ({model})",
        "branch": conflict.get("branch"),
        "task_id": conflict.get("task_id"),
        "files": conflict.get("files"),
        **({"procedures": procedures} if procedures else {}),
    }
    try:
        answer = await asyncio.to_thread(_ask, company_id, model, system, prompt)
    except Exception as exc:  # noqa: BLE001 - The conflict waits for a person.
        return _keep(
            engine, row_id, {**note, "status": "failed", "reason": str(exc)[:300]}
        )
    files, why = parse(answer, conflict.get("stages") or [])
    if why:
        status = "refused" if why.startswith("the resolver refused") else "unusable"
        return _keep(engine, row_id, {**note, "status": status, "reason": why})
    note["claim"] = claim_of(files)
    try:
        report = await workspace_daemon.daemon_request(
            nats_client,
            "workspace.git.resolve",
            {
                **spec_base,
                "merge": conflict.get("branch"),
                "files": files,
                "resolver": note["resolver"],
            },
            timeout,
        )
    except Exception as exc:  # noqa: BLE001 - A daemon that cannot resolve leaves it to a person.
        reason = str(getattr(exc, "message", "") or exc)[:300]
        return _keep(engine, row_id, {**note, "status": "failed", "reason": reason})
    return _keep(
        engine,
        row_id,
        {**note, "status": status_of(report), "observed": observed_of(report)},
    )


__all__ = [
    "CLAIM_MAX_CHARS",
    "MAX_PER_SPRINT",
    "REQUESTED_BY",
    "attempts",
    "claim_of",
    "lock_files_part",
    "observed_of",
    "parse",
    "procedures_text",
    "prompt_for",
    "resolvable",
    "resolve",
    "resolver_procedures",
    "status_of",
]
