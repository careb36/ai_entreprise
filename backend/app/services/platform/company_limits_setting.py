"""A company's limits on its agents' work: read, and changed by an Owner,
audited (issue #766; the limits as data are
``services/contracts/company_limits.py``, the Developer's profile that
applies them ``services/models/model_profile.py``, the rework budget
``services/loop/worker/qa_review.rework_limit``).

``companies.limits`` is ``null`` (the deployment's values) or an object of
some limits. Any member reads them with ``GET /v1/companies/{id}/limits``,
beside the deployment's defaults and the ceilings; only an Owner changes
them (``PUT``), never a Manager and never the Manager agent, since each
raises or lowers what a task may spend. Each change is audited as
``company_limits_changed`` with both values and the account (``user_id``,
and ``token_id`` for an API token), as ``run_window_changed``.

A stored value outside the current range is clamped toward the strict side
by ``company_limits.parse`` (issue #925). ``stored`` logs each such value
once per process, and ``GET`` shows them under ``adjusted`` with what
applies, so an Owner sees it and can set a value again.
"""

from __future__ import annotations

import logging
from typing import Any

from config import settings
from models.company import Company
from sqlmodel import Session

from services.contracts import company_limits, refusals
from services.platform.agent_service import AgentService

AUDIT_ACTION = "company_limits_changed"

logger = logging.getLogger(__name__)
# (company, limit, stored, applied) already logged by this process.
_reported: set[tuple[int, str, str, str]] = set()


class LimitsRefused(ValueError):
    """A change the backend refuses; ``detail`` is the HTTP body's."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def deployment_defaults() -> dict[str, int]:
    """What applies where a company sets nothing (``docs/CONFIGURATION.md``)."""
    return {
        "tool_rounds": int(settings.DEVELOPER_TOOL_ROUNDS),
        "result_max_chars": int(settings.MCP_RESULT_MAX_CHARS),
        "max_output_tokens": max(0, int(settings.DEVELOPER_MAX_OUTPUT_TOKENS)),
        "max_reworks": company_limits.deployment_rework_limit(
            settings.MAX_REWORKS, settings.AUTOPILOT_MAX_REWORK_CYCLES
        ),
        "sprint_budget_cents": 0,
        "budget_warn_percent": company_limits.DEFAULT_BUDGET_WARN_PERCENT,
    }


def stored(session: Session, company_id: int | None) -> dict[str, int]:
    """The company's valid limits (``{}`` for none, or an unknown company)."""
    company = session.get(Company, company_id) if company_id is not None else None
    raw = company.limits if company else None
    if company_id is not None:
        _report(company_id, company_limits.adjusted(raw))
    return company_limits.parse(raw)


def _report(company_id: int, adjusted: list[dict[str, Any]]) -> None:
    """Log each stored value that does not apply as written, once."""
    for entry in adjusted:
        seen = (
            company_id,
            str(entry["limit"]),
            repr(entry["stored"]),
            repr(entry["applied"]),
        )
        if seen in _reported:
            continue
        _reported.add(seen)
        if entry["applied"] is None:
            logger.warning(
                "Company %s: stored limit %r is not a known limit and applies nothing",
                company_id,
                entry["limit"],
            )
        else:
            logger.warning(
                "Company %s: stored %s=%r is outside the accepted range; %s applies"
                " (clamped toward the strict side, CONTRIBUTING.md section 6)",
                company_id,
                entry["limit"],
                entry["stored"],
                entry["applied"],
            )


def state(session: Session, company_id: int) -> dict[str, Any]:
    """What ``GET /v1/companies/{id}/limits`` shows."""
    company = session.get(Company, company_id)
    return {
        "company_id": company_id,
        "limits": stored(session, company_id) or None,
        "adjusted": company_limits.adjusted(company.limits if company else None),
        "defaults": deployment_defaults(),
        "floors": dict(company_limits.FLOORS),
        "ceilings": dict(company_limits.CEILINGS),
    }


def set_limits(
    session: Session,
    company_id: int,
    raw: Any,
    *,
    by: str,
    user_id: int | None,
    token_id: int | None,
) -> dict[str, Any]:
    """Set or clear the company's limits (an Owner's call, checked by the router); audited."""
    company = session.get(Company, company_id)
    if company is None:
        raise LimitsRefused(404, refusals.say("company_not_found"))
    try:
        limits = company_limits.validate(raw)
    except company_limits.InvalidLimits as exc:
        raise LimitsRefused(422, refusals.of(exc)) from exc
    before = company_limits.parse(company.limits) or None
    if before != limits:
        company.limits = limits
        session.add(company)
        AgentService().audit_interaction(
            session=session,
            company_id=company_id,
            interaction_id=f"company:{company_id}:limits",
            agent_id=f"human:{by}",
            action=AUDIT_ACTION,
            details={
                "company_id": str(company_id),
                "user_id": user_id,
                "token_id": token_id,
            },
            result={"from": before, "to": limits},
            decision_signature=None,
            cost_tokens=0,
        )
        session.commit()
    return state(session, company_id)
