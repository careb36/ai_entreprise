"""A monitor on each company's anchor coverage: an alert when it leaves ``covered`` (issue #830).

``docs/archive/design/AUDIT_ANCHORS.md``, Verification. ``audit_anchors.coverage``
re-checks every anchor when someone asks; until now nobody was told when it
stopped being ``covered``. The cadence loop (one replica at a time,
``anchoring.run_cadence``) calls ``run``, which checks each company whose
anchors are on, at most every ``CHECK_MINUTES``, and keeps the state on its
settings row (``coverage_alert``):

- ``mismatch``: an anchor no longer matches the chain or its own proof
  (``anchor_mismatch``): the chain was rewritten, or the anchor was.
- ``stale``: the oldest row no anchor covers has waited longer than the
  cadence and ``GRACE`` (``uncovered_tail``, ``no_anchors``): anchoring
  stopped working, or its deliveries fail.
- ``covered``: every row is covered, or the uncovered tail is younger than
  that, so the next cadence anchor covers it. An alert for every new row
  would page a person for nothing (Google SRE book, "Monitoring Distributed
  Systems": every alert must be actionable).
- ``empty``: no chain yet.

When the state leaves ``covered`` for ``stale`` or ``mismatch``, or turns to
``mismatch`` from any other state, the company is told through the existing
paths, in the same transaction as the new state: a security notice to each
Owner (``notifications``, kind ``audit_anchors_uncovered``: always in the
app, an email by default), and, when the Owner posts anchors to the
company's webhook, a signed ``audit_anchor_coverage`` event through the
outbox (``webhooks.enqueue``). The way back to ``covered`` is posted to the
webhook too. A company's first check records its state and alerts only on a
mismatch. Each alert and each return to ``covered`` is an audit row; the
other changes (a first check, ``empty`` to ``covered``) only update the state,
so the monitor does not itself lengthen the chain at every cadence.

The monitor reads the factory's own database, like the coverage report: it
catches a broken anchoring or a careless rewrite, not an insider who also
controls the monitor; the external verification is the control for that.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from logging_config import logger
from models import AuditAnchorSettings, AuditLog
from sqlmodel import Session, select

from services.integrations import webhooks
from services.platform import audit_anchors, notifications
from services.platform.agent_service import AgentService

CHECK_MINUTES = 15
GRACE = timedelta(minutes=15)
KIND = "audit_anchors_uncovered"
EVENT = "audit_anchor_coverage"
ALERTING = ("stale", "mismatch")


def _naive(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment


def _row_time(session: Session, company_id: int, seq: int) -> datetime | None:
    return session.exec(
        select(AuditLog.created_at)
        .where(AuditLog.company_id == company_id)
        .where(AuditLog.chain_seq == seq)
    ).first()


def state_of(
    session: Session, settings: AuditAnchorSettings, now: datetime
) -> tuple[str, dict[str, Any]]:
    """The monitor's state for the company now, and the coverage facts it rests on."""
    report = audit_anchors.coverage(session, settings.company_id)
    facts: dict[str, Any] = {
        "coverage": report["status"],
        "head_seq": report["head_seq"],
        "covered_through": report["covered_through"],
        "failures": len(report["failures"]),
    }
    if report["status"] == "anchor_mismatch":
        return "mismatch", facts
    if report["status"] == "empty":
        return "empty", facts
    uncovered = report["uncovered"]
    if not uncovered:
        return "covered", facts
    since = _row_time(session, settings.company_id, int(uncovered["from"]))
    facts["uncovered_from"] = uncovered["from"]
    allowed = timedelta(minutes=settings.cadence_minutes) + GRACE
    if since is not None and _naive(now) - _naive(since) <= allowed:
        return "covered", facts
    return "stale", facts


def _alerts(previous: str | None, state: str) -> bool:
    if state == "mismatch":
        return previous != "mismatch"
    return state in ALERTING and previous == "covered"


def _tell(
    session: Session,
    settings: AuditAnchorSettings,
    previous: str | None,
    state: str,
    facts: dict[str, Any],
    now: datetime,
) -> None:
    company_id = settings.company_id
    alert = _alerts(previous, state)
    back = state == "covered" and previous in ALERTING
    if not (alert or back):
        return  # A first check, or empty to covered: the state is kept, nobody is told.
    if alert:
        notifications.notify(
            session,
            company_id,
            notifications.owners(session, company_id),
            KIND,
            int(settings.id or 0),
            dedupe_key=f"{KIND}:{company_id}:{state}:{now.isoformat()}",
        )
    hook = webhooks.get(session, company_id)
    if settings.publish_webhook and hook is not None and hook.enabled:
        webhooks.enqueue(
            session, hook, EVENT, {"status": state, "previous": previous, **facts}
        )
    # An alert or its end is an audit row. Its own row is a tail the next
    # cadence anchor covers, within the grace: it never alerts by itself.
    AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"audit-anchors:{company_id}",
        agent_id="system:anchor_monitor",
        action="audit_anchor_coverage_changed",
        details={"company_id": company_id},
        result={"status": state, "previous": previous, **facts},
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def check(session: Session, settings: AuditAnchorSettings, now: datetime) -> str:
    """Check one company and record its state; the caller commits. The state."""
    state, facts = state_of(session, settings, now)
    previous = settings.coverage_alert
    settings.coverage_checked_at = _naive(now)
    if state != previous:
        _tell(session, settings, previous, state, facts, now)
        settings.coverage_alert = state
        settings.coverage_alert_at = _naive(now)
    session.add(settings)
    return state


def due(settings: AuditAnchorSettings, now: datetime) -> bool:
    last = settings.coverage_checked_at
    return last is None or _naive(now) - _naive(last) >= timedelta(
        minutes=CHECK_MINUTES
    )


def run(session: Session, now: datetime | None = None) -> dict[int, str]:
    """Check every company whose anchors are on and whose check is due; their states."""
    now = now or datetime.now(UTC)
    states: dict[int, str] = {}
    for settings in session.exec(
        select(AuditAnchorSettings).where(AuditAnchorSettings.enabled.is_(True))  # type: ignore[attr-defined]
    ).all():
        if not due(settings, now):
            continue
        try:
            states[settings.company_id] = check(session, settings, now)
            session.commit()
        except Exception as exc:  # noqa: BLE001 - One company never stops the others.
            session.rollback()
            logger.warning(
                "Anchor coverage of company %s not checked: %s",
                settings.company_id,
                exc,
            )
    return states
