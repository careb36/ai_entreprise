"""What QA's verdict leads to on Glassroom (the task worker's review stage).

``qa_review`` records a verdict and calls ``announce_verdict``: a rework
scheduled, a task blocked for triage, an approval held for a person, or a
task done; an approval, held or not, may close the sprint. Moved out of
``qa_review``, which is at its size limit (issue #829, slice 7).
"""

from typing import Any

from logging_config import setup_logger
from models import BacklogItem, Sprint
from nats_client import NATSClient

from services.loop.worker import close
from services.platform.glassroom import publish_glassroom
from services.tasks.board import DELIVERY_GATE_AUTHOR

logger = setup_logger("fabrique-task-worker")


async def announce_verdict(
    nats_client: NATSClient,
    item: BacklogItem,
    sprint: Sprint,
    reviewer_dict: dict[str, Any],
    *,
    normalized_review: str,
    needs_work: bool,
    autopilot_rework_allowed: Any,
    previous_reworks: int,
    risk_hold: bool,
    risk_check: dict[str, Any] | None,
    limit: int,
) -> None:
    """The verdict on Glassroom; an approval, held or not, may close the sprint."""
    cap = limit
    if needs_work:
        if autopilot_rework_allowed:
            await publish_glassroom(
                nats_client,
                sprint.id,
                {
                    "type": "status",
                    "semantic_type": "task.rework_scheduled",
                    "source": "task_worker",
                    "agent": "System",
                    "role": "System",
                    "task_id": item.id,
                    "task_status": "todo",
                    "phase": "rework",
                    "rework_count": previous_reworks + 1,
                    "rework_limit": cap,
                    "task": f"Reviewed: {item.title}",
                    "message": f"🔁 Autopilot accepted QA feedback for: {item.title}. Rework attempt {previous_reworks + 1}/{cap}.",
                    "message_key": "glassroom.events.rework_scheduled",
                    "message_params": {
                        "task": item.title,
                        "attempt": previous_reworks + 1,
                        "limit": cap,
                    },
                    "preview": normalized_review[:200],
                },
            )
            logger.info(
                "Reviewed item=%s → todo (autopilot rework) by %s [reworks=%s/%s]",
                item.id,
                reviewer_dict["name"],
                previous_reworks + 1,
                cap,
            )
        else:
            await publish_glassroom(
                nats_client,
                sprint.id,
                {
                    "type": "error",
                    "semantic_type": "task.blocked",
                    "source": "task_worker",
                    "agent": reviewer_dict["name"],
                    "role": reviewer_dict["role"],
                    "task_id": item.id,
                    "task_status": "blocked",
                    "phase": "qa_gate",
                    "rework_count": previous_reworks + 1,
                    "rework_limit": cap,
                    "task": f"Reviewed: {item.title}",
                    "message": f"❌ {reviewer_dict['name']} requested rework for: {item.title}. Blocked for manual triage.",
                    "message_key": "glassroom.events.rework_blocked",
                    "message_params": {
                        "agent": reviewer_dict["name"],
                        "task": item.title,
                    },
                    "preview": normalized_review[:200],
                },
            )
            logger.info(
                "Reviewed item=%s → blocked (needs work gate) by %s [reworks=%s/%s]",
                item.id,
                reviewer_dict["name"],
                previous_reworks + 1,
                cap,
            )
    elif risk_hold:
        await publish_glassroom(
            nats_client,
            sprint.id,
            {
                "type": "status",
                "semantic_type": "task.awaiting_person",
                "source": "task_worker",
                "agent": DELIVERY_GATE_AUTHOR,
                "role": "System",
                "task_id": item.id,
                "task_status": "blocked",
                "phase": "risk_hold",
                "risk_tier": risk_check.get("tier"),
                "task": f"Reviewed: {item.title}",
                "message": f"🛡️ {reviewer_dict['name']} approved {item.title}; "
                "high-risk delivery, waiting for a person to accept it.",
                "message_key": "glassroom.events.awaiting_person",
                "message_params": {"agent": reviewer_dict["name"], "task": item.title},
                "preview": "; ".join(risk_check.get("reasons") or [])[:200],
            },
        )
        logger.info(
            "Reviewed item=%s → blocked (high risk, awaiting a person)",
            item.id,
        )
        await close._finalize_sprint_if_ready(nats_client, sprint.id)
    else:
        await publish_glassroom(
            nats_client,
            sprint.id,
            {
                "type": "agent_complete",
                "semantic_type": "task.approved",
                "source": "task_worker",
                "agent": reviewer_dict["name"],
                "role": reviewer_dict["role"],
                "task_id": item.id,
                "task_status": "done",
                "phase": "qa_approved",
                "task": f"Reviewed: {item.title}",
                "message": f"✅ {reviewer_dict['name']} approved: {item.title} → done",
                "message_key": "glassroom.events.approved",
                "message_params": {"agent": reviewer_dict["name"], "task": item.title},
                "preview": normalized_review[:200],
            },
        )

        logger.info("Reviewed item=%s → done by %s", item.id, reviewer_dict["name"])
        await close._finalize_sprint_if_ready(nats_client, sprint.id)
