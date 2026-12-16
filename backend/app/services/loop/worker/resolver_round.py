"""Resolver procedures kept or reverted on the conflict metrics (issue #781, point 7).

A procedure whose role is ``roles.CONFLICT_RESOLVER`` is read by the DevOps
agent when it resolves a sprint's merge conflict
(``release/conflict_resolution``), and by no task, so the board's numbers
(rework, blocked tasks, claimed and not verified) say nothing about it. The
2026-10-18 amendment asks that a procedure change to the resolver be kept or
reverted on deterministic numbers: here, the company's integration rows read
by ``contracts/conflict_counts`` (what git and the daemon observed, and the
daemon's verdict on each DevOps resolution; never DevOps's word).

The windows are every procedure's (``procedures``): the last
``BASELINE_SPRINTS`` completed sprints up to its adoption, and the first
``MEASURE_AFTER_SPRINTS`` completed after it. It is

- **reverted** when, by more than ``procedures.GAP_TOLERANCE`` (the extra
  share the board tolerates), the share of DevOps attempts committed fell, or
  the share of committed resolutions later held or reverted grew. The version
  it replaced comes back, as ``procedures.evaluate`` does;
- **unmeasured** (it stays) when either window had no DevOps attempt, or a
  share has nothing to divide by in both: nothing to compare with;
- **kept** otherwise.

Every threshold is read from ``procedures``, the protected module; none is
defined here. The procedure round (``procedures_round``) runs this before
``procedures.evaluate``, in the same session, and this decides every resolver
procedure that has its sprints, so the board's evaluation (which skips a
procedure with an outcome) never judges one on numbers it cannot move. If
this fails, the board's evaluation waits for the next close; the windows are
fixed, so both decide on the same sprints then.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from models import Procedure
from models.integration import SprintIntegration
from sqlmodel import Session, select

from services.contracts import roles
from services.contracts.conflict_counts import agent_shares, compute
from services.learning import procedures

MEASURED_BY = "conflict_metrics"
# Each share and whether a rise (True) or a fall (False) is worse.
JUDGED = (("committed_share", False), ("held_share", True), ("reverted_share", True))


def shares(session: Session, company_id: int, sprint_ids: list[int]) -> dict[str, Any]:
    """The resolver's numbers over *sprint_ids*, from the integration rows only."""
    rows = (
        session.exec(
            select(SprintIntegration).where(
                SprintIntegration.company_id == company_id,
                SprintIntegration.sprint_id.in_(sprint_ids),
            )
        ).all()
        if sprint_ids
        else []
    )
    return {"sprints": len(sprint_ids), **agent_shares(compute(company_id, rows))}


def verdict(before: dict[str, Any], after: dict[str, Any]) -> str:
    """``reverted``, ``kept`` or ``unmeasured``: pure, so it is tested alone."""
    if not before.get("attempts") or not after.get("attempts"):
        return "unmeasured"
    compared = False
    for key, rise_is_worse in JUDGED:
        old, new = before.get(key), after.get(key)
        if old is None or new is None:
            continue
        compared = True
        change = new - old if rise_is_worse else old - new
        if change > procedures.GAP_TOLERANCE:
            return "reverted"
    return "kept" if compared else "unmeasured"


def _revert(session: Session, procedure: Procedure) -> None:
    procedure.status = "retired"
    procedure.retired_at = datetime.now(UTC)
    if procedure.supersedes_id:
        previous = session.get(Procedure, procedure.supersedes_id)
        if previous is not None and previous.status == "retired":
            previous.status = "active"
            previous.retired_at = None
            previous.outcome = {**(previous.outcome or {}), "result": "restored"}
            session.add(previous)


def evaluate(session: Session, company_id: int) -> list[Procedure]:
    """Keep or revert every active resolver procedure with its sprints after adoption."""
    decided = []
    pending = session.exec(
        select(Procedure).where(
            Procedure.company_id == company_id,
            Procedure.role == roles.CONFLICT_RESOLVER,
            Procedure.status == "active",
            Procedure.baseline.is_not(None),
            Procedure.outcome.is_(None),
        )
    ).all()
    for procedure in pending:
        adopted = procedure.adopted_after_sprint_id or 0
        after = procedures.completed_sprint_ids(session, company_id, adopted)
        if len(after) < procedures.MEASURE_AFTER_SPRINTS:
            continue
        after = after[: procedures.MEASURE_AFTER_SPRINTS]
        before = [
            s
            for s in procedures.completed_sprint_ids(session, company_id)
            if s <= adopted
        ][-procedures.BASELINE_SPRINTS :]
        numbers_before = shares(session, company_id, before)
        numbers_after = shares(session, company_id, after)
        result = verdict(numbers_before, numbers_after)
        # The board's numbers too, so the procedures' history reads real ones.
        procedure.outcome = {
            **procedures.board_metrics(session, after),
            "result": result,
            "measured_by": MEASURED_BY,
            "conflicts_before": numbers_before,
            "conflicts_after": numbers_after,
        }
        if result == "reverted":
            _revert(session, procedure)
        session.add(procedure)
        decided.append(procedure)
    session.flush()
    return decided


def _shown(value: Any) -> str:
    return "-" if value is None else str(value)


def describe_outcome(procedure: Procedure) -> str:
    """One line for the team: what the conflict metrics said about *procedure*."""
    outcome = procedure.outcome or {}
    before, after = (
        outcome.get("conflicts_before") or {},
        outcome.get("conflicts_after") or {},
    )
    numbers = ", ".join(
        f"{key.removesuffix('_share')} {_shown(before.get(key))} → {_shown(after.get(key))}"
        for key, _ in JUDGED
    )
    name = f'Procedure "{procedure.title}" (merge conflicts, v{procedure.version})'
    result = outcome.get("result")
    if result == "reverted":
        return (
            f"{name} is reverted: DevOps's conflict resolutions got worse ({numbers})."
        )
    if result == "unmeasured":
        return f"{name} stays, unmeasured: no DevOps conflict resolution to compare ({numbers})."
    return f"{name} is kept ({numbers})."
