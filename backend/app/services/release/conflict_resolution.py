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
resolved, the files and regions, the daemon's report (observed) and the
commit. A refusal, a failed call or a failed check leaves the conflict
waiting for a person as before; dropping either side's work is a person's
decision. A committed resolution is followed by the integration again
(``integration_jobs``), which runs the whole suite on the result; publishing
still waits for a person to merge.

At most ``MAX_PER_SPRINT`` resolutions are attempted per sprint, so a
resolver that keeps failing cannot loop. Without a DevOps agent, or a
conflict report without regions (an older daemon, a file left out for size),
nothing is attempted.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from config import settings
from llm_proxy_client import LLMProxyClient
from logging_config import setup_logger
from models import Agent
from models.integration import SprintIntegration
from sqlmodel import Session, select

from services.contracts import roles
from services.models import company_models
from services.workspace import workspace_daemon

logger = setup_logger(__name__)

MAX_PER_SPRINT = 3
REQUESTED_BY = "system:conflict_resolution"
RESOLVE_TIMEOUT_SECONDS = 120.0
DEVOPS_TIMEOUT_SECONDS = 180.0
DEVOPS_MAX_TOKENS = 8000
PROMPT_MAX_CHARS = 60_000
REFUSE = "REFUSE:"
_BLOCK = re.compile(
    r"^=== (?P<path>\S+) region (?P<n>\d+)\n(?P<text>.*?)^=== end\s*$",
    re.DOTALL | re.MULTILINE,
)

PROMPT = """You are the team's DevOps engineer. Merging task branch {branch} into
the sprint branch stopped at a conflict. For each conflict region below you see
OURS (what the sprint branch holds, from tasks merged before), BASE (the common
ancestor) and THEIRS (the task branch), with a few lines around it.

Write the text each region becomes. Keep the work of both sides: every line
OURS or THEIRS added relative to BASE must still be there, combined so the code
works. Do not change anything outside the regions; the platform keeps the rest
of each file as git merged it and checks your answer (no conflict markers, the
file parses, no line either side added is lost). If the two sides cannot both
be kept, or you are unsure, answer only with a line "REFUSE: <why>" and a
person decides.

Answer with one block per region, in this exact form and nothing else:

=== <path> region <number>
<the region's new text>
=== end

The tasks: {tasks}

{regions}
"""


def _regions_text(stages: list[dict[str, Any]]) -> str:
    parts = []
    for stage in stages:
        for n, region in enumerate(stage.get("regions") or [], start=1):
            parts.append(
                f"## {stage['path']} region {n}\n"
                f"--- before ---\n{region.get('before', '')}\n"
                f"--- OURS ---\n{region.get('ours', '')}"
                f"--- BASE ---\n{region.get('base', '')}"
                f"--- THEIRS ---\n{region.get('theirs', '')}"
                f"--- after ---\n{region.get('after', '')}\n"
            )
    return "\n".join(parts)


def resolvable(conflict: dict[str, Any] | None) -> bool:
    """Whether the conflict report carries every file's regions, none left out."""
    stages = (conflict or {}).get("stages")
    files = (conflict or {}).get("files") or []
    if not stages or not files or len(stages) != len(files):
        return False
    return all(
        s.get("regions") and not s.get("left_out") and not s.get("truncated")
        for s in stages
    )


def prompt_for(conflict: dict[str, Any], tasks: list[dict[str, Any]] | None) -> str:
    """The DevOps prompt for *conflict*; the task titles name what each side is for."""
    titles = "; ".join(
        f"#{t.get('task_id')} {t.get('title')}" for t in (tasks or []) if t.get("title")
    )
    return PROMPT.format(
        branch=conflict.get("branch") or "the task branch",
        tasks=titles or "(not recorded)",
        regions=_regions_text(conflict.get("stages") or []),
    )[:PROMPT_MAX_CHARS]


def parse(text: str, stages: list[dict[str, Any]]) -> tuple[list[dict], str | None]:
    """``(files, None)`` with each file's region texts in order, or ``([], why)``.

    Every region of every conflicted file must be answered exactly once; a
    refusal, a missing or extra block is a reason, never a partial answer.
    """
    stripped = (text or "").strip()
    if stripped.upper().startswith(REFUSE):
        return [], "the resolver refused: " + stripped[len(REFUSE) :].strip()[:300]
    answers: dict[tuple[str, int], str] = {}
    for m in _BLOCK.finditer(text or ""):
        key = (m.group("path"), int(m.group("n")))
        if key in answers:
            return [], f"region {key[1]} of {key[0]} answered twice"
        answers[key] = m.group("text")
    files = []
    for stage in stages:
        count = len(stage.get("regions") or [])
        texts = [answers.pop((stage["path"], n), None) for n in range(1, count + 1)]
        if any(t is None for t in texts):
            return [], f"not every region of {stage['path']} was answered"
        files.append({"path": stage["path"], "regions": texts})
    if answers:
        return [], "answers for regions that are not in conflict"
    return files, None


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
        prompt = prompt_for(conflict, row.tasks)
        spec_base = {"workspace_root": row.repository, "branch": row.branch}
        system = agent.system_prompt
    note: dict[str, Any] = {
        "resolver": f"DevOps ({model})",
        "branch": conflict.get("branch"),
        "task_id": conflict.get("task_id"),
        "files": conflict.get("files"),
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
            RESOLVE_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - A daemon that cannot resolve leaves it to a person.
        reason = str(getattr(exc, "message", "") or exc)[:300]
        return _keep(engine, row_id, {**note, "status": "failed", "reason": reason})
    observed = {
        "commit": report.get("commit"),
        "problems": report.get("problems") or [],
        "file_checks": [
            {"path": f.get("path"), "ok": f.get("ok"), "problems": f.get("problems")}
            for f in report.get("files") or []
        ],
    }
    status = (
        "committed" if report.get("ok") and report.get("commit") else "checks_failed"
    )
    return _keep(engine, row_id, {**note, "status": status, "observed": observed})


__all__ = [
    "MAX_PER_SPRINT",
    "REQUESTED_BY",
    "attempts",
    "parse",
    "prompt_for",
    "resolvable",
    "resolve",
]
