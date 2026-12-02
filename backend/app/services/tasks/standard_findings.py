"""Company standard findings on the board (issue #700, decision 10;
``docs/archive/design/COMPANY_STANDARDS.md`` §8, §12 decision 10).

A company standard of severity ``finding`` that failed does not refute a
delivery: the Verifier lists it in its ``company_standards`` check. This
module counts them as a board number of their own, **standard findings per
delivery**, next to rework and never folded into it, so the numbers tell a
new standard's effect from the producers' quality.

A delivery is one verification of a task-worker run that carries a
``company_standards`` check (each attempt counts). Only what the Verifier
recorded is read: the check's ``findings`` (failed findings no exception
covers), its ``outcome`` and the version it applied. No agent's word is
read (rules 1 and 2).

- ``deliveries``: one row per such verification, for a set of tasks.
- ``per_sprint``: ``{sprint_id: {"deliveries", "findings", "per_delivery"}}``
  for the sprints' list and the board's numbers.
- ``summary``: the same over several sprints, for the procedures' numbers
  and the retrospective.
- ``of_version``: every delivery judged by one standards version since a
  time, for its measurement.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from models import BacklogItem
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from sqlmodel import Session, select

# ``services/evidence/company_standards_check.CHECK_NAME``; tasks may not
# import evidence, and the name is part of the stored record.
CHECK_NAME = "company_standards"
REF_PREFIX = "task-"
# Bounds a measurement's read: the latest verifications first.
MAX_ROWS = 20_000


def _check(checks: Any) -> dict[str, Any] | None:
    for check in checks or []:
        if isinstance(check, dict) and check.get("name") == CHECK_NAME:
            return check
    return None


def _row(verification: Verification, item_id: int | None) -> dict[str, Any] | None:
    check = _check(verification.checks)
    if check is None:
        return None
    findings = [f for f in check.get("findings") or [] if isinstance(f, str)]
    return {
        "verification_id": verification.id,
        "item_id": item_id,
        "outcome": check.get("outcome"),
        "set_version_id": (check.get("set") or {}).get("set_version_id"),
        "findings": findings,
        "failed": [f for f in check.get("failed") or [] if isinstance(f, str)],
        "unjudged": [f for f in check.get("unjudged") or [] if isinstance(f, str)],
    }


def deliveries(
    session: Session, company_id: int, item_ids: Iterable[int]
) -> list[dict]:
    """One row per verification of the tasks' task-worker runs that carries
    a ``company_standards`` check, oldest first."""
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return []
    runs = dict(
        session.exec(
            select(AgentRun.id, AgentRun.external_ref).where(
                AgentRun.company_id == company_id,
                AgentRun.producer == TASK_WORKER_PRODUCER,
                AgentRun.external_ref.in_([f"{REF_PREFIX}{i}" for i in ids]),  # type: ignore[attr-defined]
            )
        ).all()
    )
    if not runs:
        return []
    out = []
    for verification in session.exec(
        select(Verification)
        .where(Verification.agent_run_id.in_(list(runs)))  # type: ignore[attr-defined]
        .order_by(Verification.id)  # type: ignore[arg-type]
    ).all():
        ref = str(runs.get(verification.agent_run_id) or "")
        item_id = (
            int(ref[len(REF_PREFIX) :]) if ref[len(REF_PREFIX) :].isdigit() else None
        )
        row = _row(verification, item_id)
        if row is not None:
            out.append(row)
    return out


def _numbers(rows: list[dict[str, Any]]) -> dict[str, Any]:
    count = len(rows)
    findings = sum(len(r["findings"]) for r in rows)
    return {
        "deliveries": count,
        "findings": findings,
        "per_delivery": round(findings / count, 3) if count else 0.0,
    }


def per_sprint(
    session: Session, company_id: int, sprint_ids: Iterable[int]
) -> dict[int, dict[str, Any]]:
    """Standard findings per delivery for each sprint in *sprint_ids*."""
    ids = list(sprint_ids)
    if not ids:
        return {}
    sprint_of = dict(
        session.exec(
            select(BacklogItem.id, BacklogItem.sprint_id).where(
                BacklogItem.sprint_id.in_(ids)  # type: ignore[attr-defined]
            )
        ).all()
    )
    grouped: dict[int, list[dict[str, Any]]] = {sid: [] for sid in ids}
    for row in deliveries(session, company_id, sprint_of):
        sid = sprint_of.get(row["item_id"])
        if sid in grouped:
            grouped[sid].append(row)
    return {sid: _numbers(rows) for sid, rows in grouped.items()}


def summary(session: Session, company_id: int, sprint_ids: Iterable[int]) -> dict:
    """Standard findings per delivery over all of *sprint_ids*."""
    ids = list(sprint_ids)
    if not ids:
        return _numbers([])
    items = session.exec(
        select(BacklogItem.id).where(BacklogItem.sprint_id.in_(ids))  # type: ignore[attr-defined]
    ).all()
    return _numbers(deliveries(session, company_id, items))


def of_version(
    session: Session, company_id: int, set_id: int, since: datetime | None
) -> list[dict[str, Any]]:
    """Every delivery the standards version *set_id* judged since *since*,
    oldest first (at most ``MAX_ROWS``, the latest kept)."""
    query = select(Verification).where(Verification.company_id == company_id)
    if since is not None:
        query = query.where(Verification.observed_at >= since)
    rows = session.exec(
        query.order_by(Verification.id.desc()).limit(MAX_ROWS)  # type: ignore[union-attr]
    ).all()
    out = []
    for verification in reversed(rows):
        row = _row(verification, None)
        if row is not None and row["set_version_id"] == set_id:
            out.append(row)
    return out
