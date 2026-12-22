"""The procedures round after a sprint closes (ADR 0014, the task worker's close stage).

``_evaluate_procedures`` keeps or reverts the company's procedures that have
enough sprints since adoption, by the board's numbers, and tells the team;
``_propose_procedures`` asks the ScrumMaster (``_ask_scrum_master_for_procedures``)
for new ones after a sprint with rework or blocked tasks, adopted at once at
autonomy level 3 and otherwise left for a Manager. ``learn`` runs both, with
the company standards round (``standards_round``): its measurement before the
ScrumMaster is asked, so the request shows this close's numbers, and its
drafts after, from the answer; ``close._learn_from_close`` calls it. The
work workflow versions in force are measured first (``_measure_workflows``,
``workflow_revert``, issue #829 slice 6), so a revert applies to the next
sprint's tasks; the ScrumMaster's proposed work workflow versions become
drafts for an Owner after the answer (``_propose_workflows``,
``workflow_proposals``, slice 6). It is a module of its own so
the close stays under the size limit. Moved out of ``task_worker``, which still re-exports these names.
"""

import asyncio
import logging
from typing import Any

from database import engine
from models import Agent, Company
from sqlmodel import Session, select

from services.contracts import roles
from services.learning import procedures, retrospective, scrum_master
from services.loop import workflow_proposals, workflow_revert
from services.loop.worker import messages, prompt, resolver_round, standards_round
from services.tasks.board import SCRUM_MASTER_ROLE

logger = logging.getLogger("fabrique-task-worker")


async def learn(
    nats_client: Any, sprint_id: int, retro_metrics: dict[str, Any]
) -> None:
    """Measure procedures and the company standards in force, then ask for
    new ones, then the company standards round with the ScrumMaster's answer
    (``standards_round``, issue #700). Each step on its own: learning never
    blocks closing."""
    company_id = retro_metrics["company_id"]
    try:
        await asyncio.to_thread(_measure_workflows, company_id, sprint_id)
    except Exception as exc:  # Learning never blocks closing.
        logger.warning(
            "Workflow measurement failed for sprint=%s: %s",
            sprint_id,
            exc,
            exc_info=True,
        )
    try:
        await asyncio.to_thread(_evaluate_procedures, company_id, sprint_id)
    except Exception as exc:  # Learning never blocks closing.
        logger.warning(
            "Procedure evaluation failed for sprint=%s: %s",
            sprint_id,
            exc,
            exc_info=True,
        )
    await standards_round.measure_round(company_id, sprint_id)
    answer = None
    try:
        answer = await asyncio.to_thread(
            _propose_procedures, company_id, sprint_id, retro_metrics
        )
    except Exception as exc:  # Learning never blocks closing.
        logger.warning(
            "Procedure proposal failed for sprint=%s: %s", sprint_id, exc, exc_info=True
        )
    await standards_round.run(nats_client, company_id, sprint_id, answer, retro_metrics)
    if answer:
        try:
            await asyncio.to_thread(
                _propose_workflows, company_id, sprint_id, answer, retro_metrics
            )
        except Exception as exc:  # Learning never blocks closing.
            logger.warning(
                "Workflow proposal failed for sprint=%s: %s",
                sprint_id,
                exc,
                exc_info=True,
            )


def _say(session: Session, company_id: int, sprint_id: int, text: str) -> None:
    session.add(
        messages._message(
            company_id,
            sprint_id,
            None,
            SCRUM_MASTER_ROLE,
            SCRUM_MASTER_ROLE,
            None,
            "proposal",
            text,
        )
    )


def _propose_workflows(
    company_id: int, sprint_id: int, answer: str, retro_metrics: dict[str, Any]
) -> None:
    """The ScrumMaster's proposed work workflow versions as drafts for an
    Owner (``workflow_proposals``), never activated here; the team is told."""
    observed = standards_round.observed_numbers(retro_metrics)
    with Session(engine) as session:
        outcomes = workflow_proposals.propose(
            session, company_id, sprint_id, answer, observed
        )
        for outcome in outcomes:
            _say(session, company_id, sprint_id, workflow_proposals.describe(outcome))
        session.commit()


def _measure_workflows(company_id: int, sprint_id: int) -> None:
    """Keep, revert or flag the work workflow versions whose window closed
    (``workflow_revert``), and tell the team."""
    with Session(engine) as session:
        for outcome in workflow_revert.evaluate(session, company_id):
            _say(session, company_id, sprint_id, workflow_revert.describe(outcome))
        session.commit()


def _evaluate_procedures(company_id: int, sprint_id: int) -> None:
    """Keep or revert procedures with enough sprints since adoption, and tell the team.

    The resolver's procedures first, on the conflict metrics
    (``resolver_round``), then the others on the board's numbers. When the
    first fails, the second waits for the next close (same fixed windows),
    so a resolver procedure is never judged on the board's numbers.
    """
    with Session(engine) as session:
        try:
            decided = resolver_round.evaluate(session, company_id)
        except Exception as exc:  # Learning never blocks closing.
            logger.warning(
                "Resolver procedure evaluation failed for sprint=%s: %s",
                sprint_id,
                exc,
                exc_info=True,
            )
            session.rollback()
            return
        decided += procedures.evaluate(session, company_id)
        for procedure in decided:
            session.add(
                messages._message(
                    company_id,
                    sprint_id,
                    None,
                    SCRUM_MASTER_ROLE,
                    SCRUM_MASTER_ROLE,
                    None,
                    "proposal",
                    resolver_round.describe_outcome(procedure)
                    if procedure.role == roles.CONFLICT_RESOLVER
                    else procedures.describe_outcome(procedure),
                )
            )
        session.commit()


def _ask_scrum_master_for_procedures(
    company_id: int, sprint_id: int, retro_metrics: dict[str, Any]
) -> tuple[str, list[str]]:
    """The ScrumMaster's answer, and the company's roles it may propose for."""
    lessons = prompt._load_recent_lessons(company_id, 0)
    with Session(engine) as session:
        agent_roles = sorted(
            {
                role
                for role in session.exec(
                    select(Agent.role).where(Agent.company_id == company_id)
                ).all()
                if role
            }
        )
        if roles.DEVOPS in agent_roles:
            # DevOps resolves the sprint's merge conflicts under these (resolver_round).
            agent_roles.append(roles.CONFLICT_RESOLVER)
        current = procedures.procedures_prompt(
            list(
                session.exec(
                    select(procedures.Procedure).where(
                        procedures.Procedure.company_id == company_id,
                        procedures.Procedure.status == "active",
                    )
                ).all()
            )
        )
        history = procedures.history_prompt(session, company_id)
        request = (
            "You are the ScrumMaster. A sprint just finished. Read how it went and decide "
            "whether a written procedure for one of the roles would have prevented its "
            "rework or blocked tasks.\n\n"
            f"## What happened\n{retrospective.summary(retro_metrics)}\n\n"
            f"## Lessons from the last sprints\n{lessons or '(none)'}\n"
            f"{current or chr(10) + '## Company Procedures' + chr(10) + '(none yet)'}"
            f"{history}\n\n"
            "A procedure is a short, concrete rule a role can follow on every task. Do not "
            "repeat an existing one, nor one that was reverted or rejected, unless you "
            "change what made it fail.\n\n"
            + procedures.proposal_format(agent_roles)
            + standards_round.request_section(session, company_id)
            + workflow_proposals.request_section(session, company_id)
        )
        model, system_prompt = scrum_master.profile(session, company_id)
    # Outside the session, usual retries: a transient error must not lose proposals.
    answer = scrum_master.ask_model(
        model, system_prompt, request, company_id=company_id
    )
    return answer, agent_roles


def _propose_procedures(
    company_id: int, sprint_id: int, retro_metrics: dict[str, Any]
) -> str | None:
    """After a sprint with rework or blocked tasks, the ScrumMaster proposes procedures.

    With ``autonomy_level`` 3 a proposal is adopted at once; otherwise it waits
    for a Manager. Either way the board's numbers keep or revert it later.
    Returns the ScrumMaster's answer: its company standard proposals become
    drafts for an Owner (``standards_round.propose``), never adopted here.
    """
    if not (retro_metrics.get("rework_cycles") or retro_metrics.get("blocked_tasks")):
        return None  # nothing went wrong: nothing to learn
    answer, allowed = _ask_scrum_master_for_procedures(
        company_id, sprint_id, retro_metrics
    )
    proposals = procedures.parse_proposals(answer, allowed)
    if not proposals:
        return answer
    with Session(engine) as session:
        company = session.get(Company, company_id)
        autonomous = bool(company and (company.autonomy_level or 0) >= 3)
        created = procedures.propose(
            session,
            company_id,
            proposals,
            SCRUM_MASTER_ROLE,
            source_sprint_id=sprint_id,
            skip_failed=True,
        )
        for procedure in created:
            if autonomous:
                procedures.adopt(session, procedure, "autonomy")
            state = (
                "Adopted (autonomy level 3)"
                if autonomous
                else "Proposed, waiting for a Manager"
            )
            session.add(
                messages._message(
                    company_id,
                    sprint_id,
                    None,
                    SCRUM_MASTER_ROLE,
                    SCRUM_MASTER_ROLE,
                    None if procedure.role == procedures.ALL_ROLES else procedure.role,
                    "proposal",
                    f'{state}: "{procedure.title}" (v{procedure.version})\n'
                    f"{procedure.body}\nWhy: {procedure.rationale or '-'}",
                )
            )
        session.commit()
    return answer
