"""What must hold before a sprint's work runs (issues #766 and #966).

A company whose deliveries cannot be verified (tests off) or whose agent
code runs without isolation (host sandbox) runs only once an Owner has
recorded that they know it (``services/platform/acknowledgements.py``). A
company without a project folder does not run at all: its deliveries would
land in ``AGENT_WORKSPACE_ROOT``, which compose sets to La Fabrique's checkout.

Two places ask:

- every endpoint that starts work (``/start_sprint``, ``/start``,
  ``/resume``, ``/dispatch``, the Manager's resume) refuses with 409 and the
  what is missing, before changing anything (``blocker``);
- the task worker, before it claims a task (``hold_task``), so a task queued
  by any other path (a follow-up sprint, a task reopened on the board, a
  dependency that finished, an acknowledgement withdrawn or expired
  meanwhile) does not run either: the sprint is paused with the reason, as
  a sprint out of credit is, and resuming it asks again.
"""

from __future__ import annotations

from typing import Any

from config import settings
from models import BacklogItem, Company, Sprint
from sqlmodel import Session

from services.contracts import text_codes
from services.loop import sprint_control
from services.platform import acknowledgements
from services.tasks import task_events
from services.workspace import sandbox

PAUSE_PREFIX = "Missing acknowledgement:"
FOLDER_PREFIX = "No project folder:"
FOLDER_REASON = text_codes.say(
    "reason.no_folder",
    f"{FOLDER_PREFIX} a Manager sets where the work is written in "
    "Settings > Project folder.",
)


def folder_missing(session: Session, company_id: int) -> bool:
    """Whether the company has nowhere of its own to write."""
    return sandbox.project_path(session, company_id) is None


def required(company: Company | None) -> list[str]:
    """The acknowledgements *company*'s configuration needs."""
    return acknowledgements.required(
        bool(settings.DELIVERY_TESTS_ENABLED), sandbox.mode_for(company)
    )


def unmet(session: Session, company_id: int) -> list[dict[str, str]]:
    """Each acknowledgement the company needs and has not recorded."""
    company = session.get(Company, company_id)
    return acknowledgements.missing(session, company_id, required(company))


def refusal(missing: list[dict[str, str]], no_folder: bool = False) -> dict[str, Any]:
    """The 409's detail: what is missing and where to settle it."""
    messages: list[str] = [FOLDER_REASON] if no_folder else []
    if missing:
        messages.append(
            f"{pause_reason(missing)}. An Owner records it in Settings > "
            "Sandbox, or the deployment turns the tests on and isolates "
            "agent code."
        )
    return {
        "message": " ".join(messages),
        "missing_project_folder": no_folder,
        "missing_acknowledgements": missing,
    }


def blocker(session: Session, company_id: int) -> dict[str, Any] | None:
    """The refusal of a start, or ``None`` when everything holds."""
    missing = unmet(session, company_id)
    no_folder = folder_missing(session, company_id)
    return refusal(missing, no_folder) if missing or no_folder else None


def hold_reason(session: Session, company_id: int) -> str | None:
    """Why the company's work must wait, as a paused sprint records it."""
    if folder_missing(session, company_id):
        return FOLDER_REASON
    missing = unmet(session, company_id)
    return pause_reason(missing) if missing else None


def pause_reason(missing: list[dict[str, str]]) -> str:
    kinds = ", ".join(m["kind"] for m in missing)
    return text_codes.say(
        "reason.missing_acknowledgement", f"{PAUSE_PREFIX} {kinds}", kinds=kinds
    )


def hold_task(engine: Any, item_id: int) -> bool:
    """``True`` when the task must not run: its sprint is paused with the reason."""
    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        sprint = session.get(Sprint, item.sprint_id) if item else None
        if item is None or sprint is None:
            return False
        reason = hold_reason(session, sprint.company_id)
        if reason is None:
            return False
        if sprint_control.pause(session, sprint, reason):
            task_events.record(
                session,
                item,
                "paused",
                task_events.SYSTEM,
                status="todo",
                text=text_codes.paused(reason),
            )
        session.commit()
        return True
