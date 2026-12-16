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
from models import Agent, Procedure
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
# What a note keeps of the proposed region texts, all files together.
CLAIM_MAX_CHARS = 20_000
MAX_DROPS = 200
_DROP = re.compile(
    r"^=== (?P<path>\S+) drop (?P<side>ours|theirs)\n(?P<lines>.*?)"
    r"^=== because (?P<reason>[^\n]+?)[ \t]*$",
    re.DOTALL | re.MULTILINE,
)
_BLOCK = re.compile(
    r"^=== (?P<path>\S+) region (?P<n>\d+)\n(?P<text>.*?)^=== end\s*$",
    re.DOTALL | re.MULTILINE,
)

# What the prompt carries of the company's resolver procedures, all together.
PROCEDURES_MAX_CHARS = 3000

PROMPT = """You are the team's DevOps engineer. Merging task branch {branch} into
the sprint branch stopped at a conflict. For each conflict region below you see
OURS (what the sprint branch holds, from tasks merged before), BASE (the common
ancestor) and THEIRS (the task branch), with a few lines around it.

Write the text each region becomes. Keep the work of both sides: every line
OURS or THEIRS added relative to BASE must still be there, combined so the code
works. Do not change anything outside the regions; the platform keeps the rest
of each file as git merged it and checks your answer (no conflict markers, the
file parses, the text outside the regions is git's merge, no test is removed,
no line either side added is lost). If a line one side added truly cannot be
kept, name it in a drop block with the reason: the platform then commits
nothing and a person decides with your proposal in view. If the two sides
cannot both be kept, or you are unsure, answer only with a line
"REFUSE: <why>" and a person decides.

Answer with one block per region, in this exact form and nothing else:

=== <path> region <number>
<the region's new text>
=== end

and, only for a line you drop, one block per reason:

=== <path> drop <ours or theirs>
<each dropped line, exactly as that side wrote it>
=== because <why it cannot be kept>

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


def procedures_text(procedures: list[Procedure]) -> str:
    """The procedures as the prompt's opening section, or ``""``."""
    if not procedures:
        return ""
    body = "\n\n".join(f"### {p.title} (v{p.version})\n{p.body}" for p in procedures)
    return (
        "## Company procedures for resolving conflicts\n"
        "Rules this company adopted for this work. Follow them; the platform's "
        "checks below still decide.\n\n" + body
    )[:PROCEDURES_MAX_CHARS] + "\n\n"


def prompt_for(
    conflict: dict[str, Any],
    tasks: list[dict[str, Any]] | None,
    procedures: str = "",
) -> str:
    """The DevOps prompt for *conflict*; the task titles name what each side is for."""
    titles = "; ".join(
        f"#{t.get('task_id')} {t.get('title')}" for t in (tasks or []) if t.get("title")
    )
    return (
        procedures
        + PROMPT.format(
            branch=conflict.get("branch") or "the task branch",
            tasks=titles or "(not recorded)",
            regions=_regions_text(conflict.get("stages") or []),
        )
    )[:PROMPT_MAX_CHARS]


def _drops(text: str, paths: set[str]) -> tuple[dict[str, list[dict]], str | None]:
    """The lines the answer names as dropped, per file, or a reason it cannot be used."""
    drops: dict[str, list[dict]] = {}
    count = 0
    for m in _DROP.finditer(text):
        path = m.group("path")
        if path not in paths:
            return {}, f"names dropped lines in {path}, which is not in conflict"
        for line in m.group("lines").splitlines():
            if line.strip():
                count += 1
                drops.setdefault(path, []).append(
                    {
                        "side": m.group("side"),
                        "line": line,
                        "reason": m.group("reason").strip()[:500],
                    }
                )
    if count > MAX_DROPS:
        return {}, f"names more than {MAX_DROPS} dropped lines"
    return drops, None


def parse(text: str, stages: list[dict[str, Any]]) -> tuple[list[dict], str | None]:
    """``(files, None)`` with each file's region texts in order, or ``([], why)``.

    Every region of every conflicted file must be answered exactly once; a
    refusal, a missing or extra block is a reason, never a partial answer. A
    file's ``drops`` are the lines the answer names as dropped (a claim the
    daemon matches against what it observes lost).
    """
    stripped = (text or "").strip()
    if stripped.upper().startswith(REFUSE):
        return [], "the resolver refused: " + stripped[len(REFUSE) :].strip()[:300]
    drops, why = _drops(text or "", {s["path"] for s in stages})
    if why:
        return [], why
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
        entry = {"path": stage["path"], "regions": texts}
        if drops.get(stage["path"]):
            entry["drops"] = drops[stage["path"]]
        files.append(entry)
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


def claim_of(files: list[dict[str, Any]]) -> dict[str, Any]:
    """What the resolver proposed, kept apart from what the daemon observed.

    Region texts are kept up to ``CLAIM_MAX_CHARS`` all together; past it a
    text is ``None`` and ``truncated`` says so. The named drops are kept whole.
    """
    budget, truncated, kept = CLAIM_MAX_CHARS, False, []
    for entry in files:
        texts = []
        for text in entry.get("regions") or []:
            if len(text) <= budget:
                texts.append(text)
                budget -= len(text)
            else:
                texts.append(None)
                truncated = True
        kept.append({"path": entry["path"], "regions": texts})
    drops = [
        {"path": entry["path"], **drop}
        for entry in files
        for drop in entry.get("drops") or []
    ]
    return {"files": kept, "drops": drops, "truncated": truncated}


def observed_of(report: dict[str, Any]) -> dict[str, Any]:
    """The daemon's report as the note keeps it: observations only."""
    keys = ("lost", "outside_unchanged", "tests", "dropped", "named_not_lost")
    return {
        "commit": report.get("commit"),
        "held": bool(report.get("held")),
        "problems": report.get("problems") or [],
        "file_checks": [
            {
                "path": f.get("path"),
                "ok": f.get("ok"),
                "problems": f.get("problems"),
                **{k: f[k] for k in keys if k in f},
            }
            for f in report.get("files") or []
        ],
    }


def status_of(report: dict[str, Any]) -> str:
    """``committed`` only with the daemon's commit; ``needs_person`` when it held the resolution."""
    if report.get("ok") and report.get("commit"):
        return "committed"
    return "needs_person" if report.get("held") else "checks_failed"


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
        spec_base = {"workspace_root": row.repository, "branch": row.branch}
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
            RESOLVE_TIMEOUT_SECONDS,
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
    "MAX_PER_SPRINT",
    "REQUESTED_BY",
    "attempts",
    "claim_of",
    "observed_of",
    "parse",
    "procedures_text",
    "prompt_for",
    "resolvable",
    "resolve",
    "resolver_procedures",
    "status_of",
]
