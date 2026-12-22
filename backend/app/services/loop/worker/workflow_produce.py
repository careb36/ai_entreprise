"""Who produces a task under its pinned workflow (``docs/WORKFLOWS.md`` §3.2
and §7.12, slice 9; issue #829).

The task worker's ``produce`` stage (``task_run._produce``) asks
``producer_of`` before it produces:

- **A built-in** (no pin), or a pinned ``produce`` step with ``producer:
  llm``: ``llm``, today's producer, byte for byte: the company's console
  producer for the role when it names one and it can run, else the model
  (``console_host.produce``, then the model call).
- **A pinned ``produce`` step with ``producer: console``**: ``console``. The
  console producer is required (``console_host.produce_required``): it never
  hands the task to the model. When it cannot run and nothing ran (no CLI
  named for the role, a cooldown, no Git workflow or project, a sandbox it
  may not run in), ``hold`` blocks the task for a person, with the reason
  and the pin, never retried; a person moves it back once the CLI can run,
  or an Owner binds another workflow. A run that ran and delivered nothing
  is recorded and blocks the task as today.
- **A pin that no longer checks out** (its sha256, or a definition the
  engine cannot run): ``refused``, the task blocked for a person
  (``workflow_engine.refuse``) before anything produces it.

Every ``produce`` step is followed by ``verify`` (I1): whoever produced it,
the delivery goes through the same delivery, Verifier and review, and the
CLI's output stays a claim (``producers/console_producer``). Nothing here
records a claim as evidence (I5).
"""

from __future__ import annotations

from logging_config import setup_logger
from models import BacklogItem, Sprint
from sqlalchemy.engine import Engine
from sqlmodel import Session

from services.contracts import text_codes, workflow_plan
from services.loop import workflow_engine
from services.platform.agent_service import AgentService
from services.tasks import task_events

logger = setup_logger("fabrique-workflow-produce")

LLM, CONSOLE = workflow_plan.LLM, workflow_plan.CONSOLE
REFUSED = "refused"
UNAVAILABLE = "console_unavailable"


def producer_of(engine: Engine, item_id: int) -> str:
    """``llm``, ``console`` or ``refused`` (the task is then blocked for a
    person) for the task's pinned workflow, its pin checked before use."""
    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        if item is None:
            return LLM
        try:
            run = workflow_engine.running(session, item)
        except workflow_engine.CannotRun as error:
            workflow_engine.refuse(session, item, error)
            session.commit()
            return REFUSED
    if run is None:
        return LLM
    return run["plan"].get("producer") or LLM


def hold(engine: Engine, item_id: int, cli: str | None, reason: str) -> None:
    """Block the task for a person: its workflow requires a console producer
    and none could run. The pin stays in force (the workflow can run once the
    CLI can); audited ``workflow_producer_unavailable``."""
    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        if item is None:
            return
        pin = workflow_engine.current_pin(session, item.id)
        who = workflow_engine.described(pin) if pin is not None else {}
        named = f"{who['name']} v{who['version']}" if who else "the task's workflow"
        task_events.record(
            session,
            item,
            "blocked",
            task_events.SYSTEM,
            status="blocked",
            text=text_codes.say(
                "workflow.no_console",
                f"Workflow {named} requires a console producer, and none could "
                f"run: {reason}. The model does not produce it in its place. "
                "Blocked for a person: move it back to To do once the CLI can run.",
                quote=reason,
                name=named if who else "—",
            ),
            payload={
                "reason": f"workflow {UNAVAILABLE}",
                "workflow": who,
                "producer": {"required": CONSOLE, "cli": cli, "why": reason},
            },
            flags=workflow_engine.PERSON_FLAGS,
        )
        sprint = session.get(Sprint, item.sprint_id)
        if sprint is not None:
            AgentService().audit_interaction(
                session=session,
                company_id=sprint.company_id,
                interaction_id=f"task:{item.id}:workflow",
                agent_id="system:workflow-engine",
                action="workflow_producer_unavailable",
                details={"task_id": item.id, "cli": cli},
                result={**who, "detail": reason},
                decision_signature=None,
                cost_tokens=0,
                commit=False,
            )
        session.commit()
    logger.warning(
        "Console producer required but unavailable for task=%s: %s", item_id, reason
    )
