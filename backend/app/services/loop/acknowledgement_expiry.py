"""The Owners are told before an acknowledgement ends (issue #966).

When the last acknowledgement a company's configuration needs ends, its next
task pauses the sprint (``preconditions.hold_task``). This worker writes one
``acknowledgement_expiring`` notice per Owner and per acknowledgement once it
is close to its end (``acknowledgements.expires_soon``), so they can renew it
first. One that the configuration no longer needs warns nobody.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from logging_config import setup_logger
from models import Company, CompanyAcknowledgement
from sqlmodel import Session, select

from services.loop import preconditions
from services.platform import acknowledgements, locks, notifications

logger = setup_logger("fabrique-acknowledgements")

KIND = "acknowledgement_expiring"
LOCK = "acknowledgement-expiry"
POLL_SECONDS = 3600


def notify_due(session: Session, now: datetime | None = None) -> int:
    """Write the notices that are due; how many. The caller commits."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    company_ids = session.exec(
        select(CompanyAcknowledgement.company_id)
        .where(
            CompanyAcknowledgement.withdrawn_at.is_(None),  # type: ignore[union-attr]
            CompanyAcknowledgement.expires_at > now,
            CompanyAcknowledgement.expires_at <= now + acknowledgements.WARN_BEFORE,
        )
        .distinct()
    ).all()
    written = 0
    for company_id in company_ids:
        for kind in preconditions.required(session.get(Company, company_id)):
            row = acknowledgements.last_to_end(session, company_id, kind, now)
            if row is None or not acknowledgements.expires_soon(row, now):
                continue
            written += len(
                notifications.notify(
                    session,
                    company_id,
                    notifications.owners(session, company_id),
                    KIND,
                    int(row.id or 0),
                    dedupe_key=f"{KIND}:{row.id}",
                )
            )
    return written


def run(engine: Any, now: datetime | None = None) -> int:
    with locks.held(engine, LOCK) as got:
        if not got:
            return 0
        with Session(engine) as session:
            written = notify_due(session, now)
            session.commit()
    return written


async def worker(engine: Any) -> None:
    """Look every hour, for the life of the backend."""
    while True:
        try:
            await asyncio.to_thread(run, engine)
        except Exception:
            logger.exception("Acknowledgement expiry check failed")
        await asyncio.sleep(POLL_SECONDS)
