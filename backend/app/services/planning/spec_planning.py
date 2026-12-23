"""From an approved specification to tasks, and back: what each task covers.

A sprint planned from a specification gets tasks that each name the
criteria they cover (``BacklogItem.covers``, ids from ``spec_check``). The
PO proposes the split; a deterministic check lists the criteria no task
covers, so nothing is forgotten silently. Each task's prompt then carries
only the requirements it covers (``requirements_context``), and QA judges
the deliverable against the same criteria. ``coverage`` reads the boards
of the sprints planned from a specification and says, per criterion,
whether a task got done, is blocked, is planned or does not exist. The PO
may read the project first and check what is already done, as for the plan
from a prompt (``planning_reads.spec_answer``, ``already_done``).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from logging_config import logger
from models import Agent, BacklogItem, Company, ProjectDiscovery, Sprint
from models.specification import Specification
from sqlalchemy.engine import Engine
from sqlmodel import Session, select, text

from services.contracts import refusals
from services.contracts import roles as catalogue
from services.evidence import acceptance, standards
from services.planning import (
    already_done,
    changelog_order,
    file_overlap,
    planning_reads,
    spec_author,
    spec_check,
    sprint_team,
    task_size,
)
from services.planning.sprint_planner import (
    _build_team_roster,
    _ensure_execution_team,
    _find_po_agent,
    named_dependencies,
    with_dependencies,
)

PLAN_MAX_TOKENS = 4096
TASK_TITLE_LIMIT = 80
TASK_DESCRIPTION_LIMIT = 500
PRIORITIES = ("critical", "high", "medium", "low")


def spec_content(spec: Specification) -> dict[str, Any]:
    return {
        "title": spec.title,
        "summary": spec.summary,
        "requirements": spec.requirements or [],
        "quality": spec.quality or [],
        "constraints": spec.constraints or [],
        "questions": spec.questions or [],
    }


class PlanRefused(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def approved_specification(
    session: Session, company_id: int, specification_id: int
) -> Specification:
    """The company's approved specification *specification_id*, or why not."""
    spec = session.get(Specification, specification_id)
    if spec is None or spec.company_id != company_id:
        raise PlanRefused(404, refusals.say("specification_not_found"))
    if spec.status != "approved":
        raise PlanRefused(
            409,
            refusals.say("plan_needs_approved_specification", status=spec.status),
        )
    return spec


def planning_context_of(
    session: Session, company_id: int
) -> tuple[Company, list[dict[str, Any]], ProjectDiscovery | None]:
    """The company, its agents as dicts and its latest discovery, for the planners."""
    company = session.get(Company, company_id)
    if not company:
        raise PlanRefused(404, refusals.say("company_not_found"))
    agents = [
        {
            "role": agent.role,
            "name": agent.name,
            "model": agent.model,
            "seniority": agent.seniority,
            "specialty": agent.specialty,
            "company_id": company_id,
        }
        for agent in session.exec(
            select(Agent).where(Agent.company_id == company_id)
        ).all()
    ]
    discovery = session.exec(
        select(ProjectDiscovery)
        .where(ProjectDiscovery.company_id == company_id)
        .order_by(text("created_at DESC"))
    ).first()
    return company, agents, discovery


def checked_covers(item: dict[str, Any], known: set[str] | None) -> list[str] | None:
    """A task's ``covers`` checked against the specification's criteria ids."""
    covers = item.get("covers")
    if not covers:
        return None
    if known is None:
        raise PlanRefused(422, refusals.say("plan_criteria_without_specification"))
    if not isinstance(covers, list):
        raise PlanRefused(422, "covers must be a list of criteria ids")
    unknown = [str(c) for c in covers if str(c) not in known]
    if unknown:
        raise PlanRefused(
            422, f"Unknown criteria for this specification: {', '.join(unknown)}"
        )
    return list(dict.fromkeys(str(c) for c in covers))


# ---------------------------------------------------------------------------
# Planning from the specification
# ---------------------------------------------------------------------------


def plan_prompt(
    po_name: str,
    spec: dict[str, Any],
    scope_size: str,
    item_limit: int,
    roster: str,
    roles: list[str],
    note: str = "",
) -> str:
    note_section = (
        # The person's note whole: never cut (issue: planner fallback).
        f"## Note from the person planning\n{note.strip()}\n\n" if note.strip() else ""
    )
    return (
        f"You are {po_name}, the PO. Plan a sprint from the specification below: "
        "split the work into tasks a single agent can deliver, and say for each task "
        "which acceptance criteria it covers, by id, and which other tasks of this "
        "plan must be done before it starts (by their exact title; a task that can "
        "start at once names none). Every criterion must be covered by at least one "
        "task of this sprint or a later one; cover the most valuable ones first.\n\n"
        f"## Specification: {spec.get('title')}\n{spec.get('summary')}\n\n"
        f"{spec_check.as_prompt(spec)}\n\n"
        f"{note_section}"
        f"## Team\n{roster}\n\n"
        f"Scope {scope_size}: at most {item_limit} tasks. Assignee is one of: {', '.join(roles)}.\n\n"
        "Answer with one JSON object and nothing else:\n"
        '{"sprint_name": "...", "goal": "...", "tasks": [{"title": "...", '
        '"description": "what to build and how it will be checked", '
        '"priority": "critical|high|medium|low", "assignee": "Developer", '
        '"covers": ["REQ-1.1", "REQ-1.2"], "depends_on": ["title of a task done first"]}]}'
    )


def _validate_tasks(
    tasks: Any, known: set[str], roles: set[str], item_limit: int
) -> list[dict[str, Any]]:
    validated = []
    named: list[list[str]] = []
    originals: list[str] = []  # the PO's titles as given, for its dependencies by title
    for task in tasks if isinstance(tasks, list) else []:
        if not isinstance(task, dict) or not task.get("title"):
            continue
        originals.append(str(task["title"]).strip())
        covers = task.get("covers") if isinstance(task.get("covers"), list) else []
        assignee = str(task.get("assignee") or "Developer")
        named.append(named_dependencies(task))
        validated.append(
            {
                "title": str(task["title"])[:TASK_TITLE_LIMIT],
                "description": str(task.get("description") or "")[
                    :TASK_DESCRIPTION_LIMIT
                ],
                "priority": task.get("priority")
                if task.get("priority") in PRIORITIES
                else "medium",
                "assignee": assignee if assignee in roles else "Developer",
                "covers": list(
                    dict.fromkeys(str(c) for c in covers if str(c) in known)
                ),
            }
        )
    # Dependencies by title (as given or as cut) or by position, checked.
    return with_dependencies(validated[:item_limit], originals, named[:item_limit])


def uncovered(spec: dict[str, Any], tasks: list[dict[str, Any]]) -> list[str]:
    """The criteria of *spec* no task in *tasks* covers, in the specification's order."""
    covered = {
        c
        for task in tasks
        if not acceptance.is_acceptance_task(task)
        for c in task.get("covers") or []
    }
    return [cid for cid in spec_check.criterion_ids(spec) if cid not in covered]


def plan_fallback(
    spec: dict[str, Any], item_limit: int, allowed: list[str] | None = None
) -> dict[str, Any]:
    """One task per requirement, in order, when no model answers; with
    *allowed* (the sprint's team, else the hired roles), only for those roles."""
    tasks = [
        {
            "title": f"{r['id']}: {r.get('title', '')}"[:TASK_TITLE_LIMIT],
            "description": (
                f"{r.get('description', '')}\n\nCovers: "
                + ", ".join(c["id"] for c in r.get("criteria") or [])
            )[:TASK_DESCRIPTION_LIMIT],
            "priority": "high" if index < 3 else "medium",
            "assignee": "Developer",
            "covers": [c["id"] for c in r.get("criteria") or []],
            "depends_on": [],
        }
        for index, r in enumerate(spec.get("requirements") or [])
    ][:item_limit]
    tasks = _with_tests(
        sprint_team.fit_tasks(tasks, allowed or []), spec, item_limit, allowed
    )
    return {
        "sprint_name": f"Sprint - {spec.get('title', '')[:40]}".strip(),
        "goal": (spec.get("summary") or spec.get("title") or "")[:140],
        "tasks": tasks,
        "uncovered": uncovered(spec, tasks),
    }


def _with_tests(
    tasks: list[dict[str, Any]],
    spec: dict[str, Any],
    item_limit: int,
    allowed: list[str] | None,
) -> list[dict[str, Any]]:
    """QA's test tasks before *tasks*, unless a sprint team leaves QA out."""
    if allowed and acceptance.QA_ROLE not in {catalogue.canonical(r) for r in allowed}:
        return tasks
    # The changelog task still comes after every task, QA's included.
    return changelog_order.last(acceptance.with_test_tasks(tasks, spec, item_limit))


def prepare_plan(
    session: Session,
    spec: Specification,
    scope_size: str,
    item_limit: int,
    agents: list[dict[str, Any]],
    note: str = "",
    sprint_roles: list[str] | None = None,
) -> dict[str, Any]:
    """Everything ``plan_from`` needs, read with *session*: plain values, so
    the call to the proxy can run in another thread without the session.

    *note* is what the person planning added for the PO; *sprint_roles* the
    sprint's team a Manager chose (``services/planning/sprint_team.py``), the only
    roles the plan may assign.
    """
    content = spec_content(spec)
    team = _ensure_execution_team(agents)
    hired = sprint_team.roles_of(agents)
    roles = sprint_team.planning_roles(hired, sprint_roles)
    model, system_prompt, po_name = spec_author.po_profile(session, spec.company_id)
    po_name = _find_po_agent(team).get("name") or po_name
    from services.planning import arch_author

    return {
        "specification_id": spec.id,
        "company_id": spec.company_id,
        "title": spec.title,
        "summary": spec.summary,
        "content": content,
        "roles": roles,
        "hired": hired,
        "team": sprint_roles,
        "item_limit": item_limit,
        "model": model,
        "system_prompt": system_prompt,
        "prompt": plan_prompt(
            po_name,
            content,
            scope_size,
            item_limit,
            _build_team_roster(sprint_team.team_agents(team, sprint_roles)),
            roles,
            note,
        )
        + sprint_team.prompt_section(hired, sprint_roles)
        + task_size.NOTE
        + arch_author.planning_context(session, spec.id)
        + standards.prompt_section(spec_author.PO_ROLE),
        "bu_id": spec_author.business_unit_id(session, spec.company_id),
    }


def plan_from(request: dict[str, Any]) -> dict[str, Any]:
    """The PO's split into tasks with ``covers`` for a ``prepare_plan``ned
    request, and what stays uncovered; no database. A failed or unusable
    answer falls back to one task per requirement."""
    content, item_limit = request["content"], request["item_limit"]
    title = request["title"]
    # The sprint's team, else every hired role: a fallback or a QA test task
    # never goes to a role the company does not have.
    allowed = request["roles"]
    parsed: Any = None
    # Why the backend saw no usable answer, as observed; None when it did.
    fallback: dict[str, str] | None = None
    reads: list[dict[str, Any]] = []  # The PO's reads, as the backend observed them.
    claim: list[dict[str, Any]] = []  # What the PO says is already done: a claim.
    try:
        answer, reads, offered = planning_reads.spec_answer(request, PLAN_MAX_TOKENS)
        parsed = json.loads(spec_author._strip_fences(answer))
        if not isinstance(parsed, dict):
            raise TypeError("not an object")
        claim = already_done.claim_of(parsed) if offered else []
    except (spec_author.SpecAuthorError, ValueError, TypeError) as exc:
        reason = (
            "model_error"
            if isinstance(exc, spec_author.SpecAuthorError)
            else "unparseable"
        )
        fallback = {"reason": reason, "detail": f"{type(exc).__name__}: {exc}"}
        logger.warning(
            "PO could not plan from specification %s: %s",
            request["specification_id"],
            exc,
        )
    tasks = (
        _validate_tasks(
            parsed.get("tasks"),
            set(spec_check.criterion_ids(content)),
            set(request["roles"]),
            item_limit,
        )
        if isinstance(parsed, dict)
        else []
    )
    verify = bool(claim) and not tasks  # Every part claimed done: tests confirm it.
    if verify:
        task = already_done.verification_task(f'the specification "{title}"', claim)
        tasks = [{**task, "covers": spec_check.criterion_ids(content)}]
    if not tasks:
        plan = plan_fallback(content, item_limit, allowed)
        fallback = fallback or {
            "reason": "too_few_tasks",
            "detail": "The answer held no usable task.",
        }
    else:
        tasks = sprint_team.fit_tasks(tasks, allowed or [])
        tasks = tasks if verify else _with_tests(tasks, content, item_limit, allowed)
        plan = {
            "sprint_name": str(parsed.get("sprint_name") or f"Sprint - {title[:40]}")[
                :70
            ],
            "goal": str(parsed.get("goal") or request["summary"] or title)[:140],
            "tasks": tasks,
            "uncovered": uncovered(content, tasks),
        }
    # A task naming more files than one delivery should change, split by area.
    plan["tasks"] = task_size.split_large(plan["tasks"], item_limit)
    # Tasks naming a common file wait for one another (#781).
    plan["tasks"] = file_overlap.ordered(plan["tasks"])
    team, reasons = sprint_team.suggested(
        parsed,
        request.get("team") or request.get("hired") or request["roles"],
        plan["tasks"],
    )
    seen = already_done.observed(reads, claim) if claim else None
    return {
        **plan,
        "planner_fallback": fallback if not tasks else None,
        "suggested_team": team,
        "team_reasons": reasons,
        "planning_reads": reads,
    } | ({"already_done_claim": claim, "already_done_observed": seen} if claim else {})


def plan(
    session: Session,
    spec: Specification,
    scope_size: str,
    item_limit: int,
    agents: list[dict[str, Any]],
    note: str = "",
    sprint_roles: list[str] | None = None,
) -> dict[str, Any]:
    """``prepare_plan`` then ``plan_from``, in one thread."""
    return plan_from(
        prepare_plan(session, spec, scope_size, item_limit, agents, note, sprint_roles)
    )


# ---------------------------------------------------------------------------
# What a task covers, in its prompts and on the board
# ---------------------------------------------------------------------------


def covers_of(item: Any) -> list[str]:
    """The criteria ids a backlog item (row or dict) covers."""
    covers = (
        item.get("covers") if isinstance(item, dict) else getattr(item, "covers", None)
    )
    return [str(c) for c in covers] if isinstance(covers, list) else []


def requirements_section(spec: dict[str, Any], covers: list[str]) -> str:
    """The prompt section for a task covering *covers*.

    A task that covers no criterion still gets the quality attributes and
    the constraints, which hold for every task of the specification.
    """
    body = spec_check.as_prompt(spec, set(covers))
    if not body:
        return ""
    if not covers:
        return (
            "\n\n## Specification rules for every task\n"
            "From the approved specification: the quality attributes and constraints "
            "every task follows, this one included.\n\n" + body
        )
    return (
        "\n\n## Requirements this task covers\n"
        "From the approved specification. Each criterion below must hold when the "
        "task is done, as a test can observe it; the review judges the deliverable "
        "against them.\n\n" + body
    )


def requirements_for(session: Session, sprint: Sprint | None, item: Any) -> str:
    """The requirements and architecture sections for *item* of *sprint*.

    Empty without a specification; the architecture part only once one is
    approved for it (``services.planning.arch_author``).
    """
    from services.planning import arch_author

    if sprint is None or sprint.specification_id is None:
        return ""
    spec = session.get(Specification, sprint.specification_id)
    if spec is None:
        return ""
    return (
        requirements_section(spec_content(spec), covers_of(item))
        + arch_author.context_for(session, sprint, item)
        + acceptance.section(session, sprint, item)
    )


def requirements_context(engine: Engine, item_id: int) -> str:
    """The requirements section for the task *item_id*, read from the database."""
    try:
        with Session(engine) as session:
            item = session.get(BacklogItem, item_id)
            if item is None:
                return ""
            return requirements_for(session, session.get(Sprint, item.sprint_id), item)
    except Exception as exc:  # noqa: BLE001 - Requirements are context; the task goes on without them.
        logger.debug("Requirements fetch failed for item=%s: %s", item_id, exc)
        return ""


async def task_requirements_context(
    nats_client: Any, engine: Engine, item_id: int, resolve_root: Any
) -> str:
    """``requirements_context``, plus the browser checks QA writes in a
    project that serves pages (``services.evidence.browser_smoke``)."""
    from services.evidence import browser_smoke
    from services.workspace import project_profile

    text = await asyncio.to_thread(requirements_context, engine, item_id)
    return await browser_smoke.with_browser_checks(
        nats_client, engine, item_id, resolve_root, text, project_profile.resolved
    )


def coverage(session: Session, spec: Specification) -> dict[str, Any]:
    """Per criterion, the tasks that cover it on the boards and where they stand.

    A criterion is ``done`` when one of its tasks got done; otherwise its
    latest task decides (a retry carried into a later sprint supersedes the
    blocked attempt): ``blocked``, or ``planned``; with no task, ``uncovered``.
    The test-writing tasks (``services.evidence.acceptance``) are listed apart as
    ``tests`` and decide nothing here; ``verified`` is whether the
    criterion's acceptance test passed in an observed run of an
    implementation task, with that run's ``last_result`` and ``test`` name.
    """
    rows = session.exec(
        select(BacklogItem, Sprint.id)
        .join(Sprint, Sprint.id == BacklogItem.sprint_id)
        .where(Sprint.specification_id == spec.id)
        .order_by(BacklogItem.id)
    ).all()
    by_criterion: dict[str, list[dict[str, Any]]] = {}
    tests_by_criterion: dict[str, list[dict[str, Any]]] = {}
    for item, sprint_id in rows:
        target = (
            tests_by_criterion if acceptance.is_acceptance_task(item) else by_criterion
        )
        for cid in covers_of(item):
            target.setdefault(cid, []).append(
                {
                    "id": item.id,
                    "sprint_id": sprint_id,
                    "title": item.title,
                    "status": item.status,
                }
            )
    observed = acceptance.verified_criteria(session, spec)
    criteria = []
    for r in spec.requirements or []:
        for c in r.get("criteria") or []:
            tasks = by_criterion.get(c["id"], [])
            seen = observed.get(c["id"]) or {}
            if any(t["status"] == "done" for t in tasks):
                status = "done"
            elif tasks:
                status = "blocked" if tasks[-1]["status"] == "blocked" else "planned"
            else:
                status = "uncovered"
            criteria.append(
                {
                    "id": c["id"],
                    "requirement_id": r["id"],
                    "tasks": tasks,
                    "tests": tests_by_criterion.get(c["id"], []),
                    "status": status,
                    "test": f"test_{acceptance.token(c['id'])}_…",
                    "verified": bool(seen.get("verified")),
                    "last_result": seen.get("result"),
                }
            )
    return {
        "criteria": criteria,
        "total": len(criteria),
        "covered": sum(1 for c in criteria if c["status"] != "uncovered"),
        "done": sum(1 for c in criteria if c["status"] == "done"),
        "verified": sum(1 for c in criteria if c["verified"]),
    }


def acceptance_summaries(session: Session, items: list[Any]) -> dict[int, str]:
    """``{item id: line}`` for a publication: how many criteria of each
    item's specification are verified by an observed passing test. The
    coverage is read once per specification, however many items share it;
    an item whose sprint was not planned from a specification gets ""."""
    lines: dict[int, str] = {}
    covered: dict[int, tuple[Specification | None, dict[str, Any] | None]] = {}
    for item in items:
        if item is None or item.id is None:
            continue
        sprint = session.get(Sprint, item.sprint_id)
        spec_id = sprint.specification_id if sprint is not None else None
        if spec_id is None:
            lines[item.id] = ""
            continue
        if spec_id not in covered:
            spec = session.get(Specification, spec_id)
            covered[spec_id] = (spec, coverage(session, spec) if spec else None)
        spec, cov = covered[spec_id]
        if spec is None or not cov or not cov["total"]:
            lines[item.id] = ""
            continue
        own = [c for c in cov["criteria"] if c["id"] in set(covers_of(item))]
        mine = (
            f"; this task's: {sum(1 for c in own if c['verified'])} of {len(own)}"
            if own
            else ""
        )
        lines[item.id] = (
            f"**Acceptance:** {cov['verified']} of {cov['total']} criteria of "
            f'"{spec.title}" verified by a passing test in an observed run '
            f"({round(100 * cov['verified'] / cov['total'])} %){mine}."
        )
    return lines


def acceptance_summary(session: Session, item: Any) -> str:
    """One item's line of ``acceptance_summaries``."""
    if item is None:
        return ""
    return acceptance_summaries(session, [item]).get(item.id, "")
