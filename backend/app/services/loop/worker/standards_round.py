"""The company standards round after a sprint closes (issue #700, part 3;
``docs/archive/design/COMPANY_STANDARDS.md`` §7, §8, §12 decisions 2, 6
and 9). ``procedures_round.learn`` runs it at the close; it never blocks the
close and never changes what is in force.

- ``measure``: the version in force measured by the board's numbers
  (``learning.company_standards_measure``): flagged to the Owners with its
  revert prepared as a draft, kept, or left to the Owner; the team is told.
  It runs before the ScrumMaster is asked, so ``request_section`` shows this
  close's numbers (§8: the triggers, rework, the claimed-not-verified share,
  findings and each standard's refutations, as information).
- ``propose``: the company standards the ScrumMaster proposed in its answer
  to the procedures round (``request_section`` adds the format to that
  request), each written as a draft on top of the version in force
  (``contracts.company_standards_drafts``) and read at the default branch's
  head like an import (guards hashed by the backend, dry run). The draft
  cites the retrospective's numbers the platform computed
  (``origin_evidence``) apart from the agent's reason (``origin_claim``, a
  claim). Dropped when it does not parse, adds a ``command``, or repeats a
  version reverted, rejected or already waiting. An agent never activates
  a standard: an Owner does (decision 8).
- ``migrate_every_delivery``: once per company, its every-delivery commands
  written as a draft of command standards
  (``planning.every_delivery_migration``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from database import engine
from models import Company
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from services.contracts import company_standards as schema
from services.contracts import company_standards_drafts as drafts
from services.learning import company_standards_measure as measurement
from services.loop.worker import messages
from services.planning import company_standards_import as importer
from services.planning import every_delivery_migration as migration
from services.platform import company_standards_proposals as proposals
from services.platform import company_standards_setting as setting
from services.tasks.board import SCRUM_MASTER_ROLE
from services.workspace import stack_roots

logger = logging.getLogger(__name__)

AGENT = f"agent:{SCRUM_MASTER_ROLE}"
SOURCE = f"proposal:{SCRUM_MASTER_ROLE}"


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


def request_section(session: Session, company_id: int) -> str:
    """The part of the ScrumMaster's request about company standards: the
    ids in force, so it does not repeat one, the version's numbers as the
    platform measured them, and the proposal format."""
    row = setting.in_force(session, company_id)
    ids = (
        [s.get("id") for s in ((row.parsed or {}).get("standards") or [])]
        if row
        else []
    )
    current = ", ".join(str(i) for i in ids) or "(none)"
    numbers = (
        measurement.retrospective_section(row.version, row.result, row.measurement)
        if row is not None
        else ""
    )
    return (
        f"\n\n## Company standards in force\n{current}{numbers}\n\n"
        + drafts.proposal_format()
    )


def measure(company_id: int, sprint_id: int) -> list[dict[str, Any]]:
    """Measure the version in force and tell the team what was decided."""
    with Session(engine) as session:
        outcomes = measurement.evaluate(session, company_id)
        for outcome in outcomes:
            _say(session, company_id, sprint_id, measurement.describe(outcome))
        session.commit()
        return outcomes


def observed_numbers(retro_metrics: dict[str, Any]) -> dict[str, Any]:
    """The retrospective's counts the platform computed; no text an agent wrote."""
    return {
        k: v
        for k, v in (retro_metrics or {}).items()
        if isinstance(v, int | float) and not isinstance(v, bool)
    }


async def propose(
    nats_client: Any,
    company_id: int,
    sprint_id: int,
    answer: Any,
    retro_metrics: dict[str, Any],
) -> list[int]:
    """Drafts from the ScrumMaster's standard proposals; their versions."""
    blocks = drafts.parse_proposals(answer if isinstance(answer, str) else "")
    if not blocks:
        return []
    created: list[int] = []
    with Session(engine) as session:
        company = session.get(Company, company_id)
        current = setting.in_force(session, company_id)
        base = bytes(current.raw) if current is not None else None
        base_ids = {
            str(s.get("id"))
            for s in ((current.parsed or {}).get("standards") or [] if current else [])
        }
        for block in blocks:
            raw = drafts.compose(
                base,
                block["body"],
                # Stable text: the same proposal keeps its sha256 across
                # sprints; the sprint is in origin_evidence.
                drafts.PROPOSAL_NOTE,
            )
            why_not = drafts.proposal_refusal(schema.parse(raw), base_ids)
            why_not = why_not or proposals.already_decided(
                session, company_id, schema.sha256_hex(raw)
            )
            if why_not is None and company is not None:
                try:
                    row = await run_in_threadpool(
                        importer.draft_from_bytes,
                        session,
                        nats_client,
                        company,
                        raw,
                        origin="agent",
                        by=AGENT,
                        source_path=SOURCE,
                        origin_evidence={
                            "sprint_id": sprint_id,
                            "base_version": current.version if current else None,
                            "retrospective": observed_numbers(retro_metrics),
                        },
                        origin_claim=block["why"],
                    )
                except importer.ImportUnavailable as exc:
                    why_not = exc.detail
                else:
                    proposals.announce(session, row)
                    created.append(row.version)
                    _say(
                        session,
                        company_id,
                        sprint_id,
                        f"Proposed a company standard as draft v{row.version}; "
                        "it waits for an Owner and is not in force.\n"
                        f"Why (the ScrumMaster's claim): {block['why']}",
                    )
            if why_not is not None:
                _say(
                    session,
                    company_id,
                    sprint_id,
                    f"A proposed company standard was dropped: {why_not}",
                )
        session.commit()
    return created


async def migrate_every_delivery(nats_client: Any, company_id: int) -> int | None:
    """Write the every-delivery draft once per company; its version or None."""
    with Session(engine) as session:
        company = session.get(Company, company_id)
        if company is None or migration.migrated(session, company_id):
            return None
        commands = stack_roots.every_delivery(company.stack_profile)
        if not commands:
            return None
        try:
            row = await run_in_threadpool(
                migration.migrate, session, nats_client, company, commands
            )
        except importer.ImportUnavailable as exc:
            logger.info(
                "Every-delivery migration skipped for company=%s: %s",
                company_id,
                exc.detail,
            )
            return None
        return row.version


async def measure_round(company_id: int, sprint_id: int) -> None:
    """``measure`` off the event loop; a failure never blocks the close."""
    try:
        await asyncio.to_thread(measure, company_id, sprint_id)
    except Exception as exc:  # noqa: BLE001 - Learning never blocks closing.
        logger.warning("Standards measurement failed for sprint=%s: %s", sprint_id, exc)


async def run(
    nats_client: Any,
    company_id: int,
    sprint_id: int,
    answer: Any,
    retro_metrics: dict[str, Any],
) -> None:
    """The round after the ScrumMaster answered (``measure_round`` ran
    before it was asked); each step on its own, none blocks the close."""
    if nats_client is None:
        return  # Drafts are read through the daemon.
    try:
        await propose(nats_client, company_id, sprint_id, answer, retro_metrics)
    except Exception as exc:  # noqa: BLE001 - Learning never blocks closing.
        logger.warning("Standards proposal failed for sprint=%s: %s", sprint_id, exc)
    try:
        await migrate_every_delivery(nats_client, company_id)
    except Exception as exc:  # noqa: BLE001 - Learning never blocks closing.
        logger.warning(
            "Every-delivery migration failed for sprint=%s: %s", sprint_id, exc
        )
