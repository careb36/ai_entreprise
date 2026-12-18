"""What the numbers decide about a work workflow version, at each sprint's
close (``docs/WORKFLOWS.md`` §3.6, §8 and §7.8, slice 6; issue #829).

``evaluate`` measures every active work version with a baseline and no
result yet (``workflow_measure``) and records the running numbers. Once its
window closed:

- **kept** or **unmeasured**: recorded on the version, audited
  ``workflow_measured``; nothing changes in force.
- **reverted**: the platform reactivates the version this one replaced
  (``workflow_definitions.revert``), audited ``workflow_reverted``, and the
  Owners are told (``workflow_reverted``). It never activates anything an
  Owner had not activated: the version restored must be the retired one
  this version's activation retired (``replaced_id``), activated by an
  Owner before, still intact, accepted by the validator and runnable by the
  engine, fitting its name's bindings and not taking another unbound
  version's kind (``restorable``). A version that replaced the built-in is
  retired and the built-in applies again, unless a binding names it.
- **flagged**: worse, and nothing the platform may restore (the reason is
  named). It stays in force, since switching to a version the backend cannot
  vouch for would be worse than a measured one (fail closed), and the
  Owners are told (``workflow_flagged``).

Tasks already pinned to a reverted version keep it until they settle; the
version restored applies to tasks started after the revert (§3.5, §9
decision 6). A version restored is ``restored`` and not measured again, as a
procedure the board restored is not. An Owner may activate a reverted
version again, and it is then measured again.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from logging_config import setup_logger
from models import WorkflowDefinition
from sqlmodel import Session, select

from services.contracts import workflows
from services.loop import workflow_bindings, workflow_definitions, workflow_measure
from services.platform import notifications

logger = setup_logger("fabrique-workflow-revert")

FLAGGED = "flagged"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def pending(session: Session, company_id: int) -> list[WorkflowDefinition]:
    """The active work versions with a baseline and no result yet."""
    return list(
        session.exec(
            select(WorkflowDefinition)
            .where(
                WorkflowDefinition.company_id == company_id,
                WorkflowDefinition.status == workflow_definitions.ACTIVE,
                WorkflowDefinition.lifecycle == workflows.WORK,
                WorkflowDefinition.result.is_(None),  # type: ignore[union-attr]
            )
            .order_by(WorkflowDefinition.id)  # type: ignore[arg-type]
        ).all()
    )


def restorable(
    session: Session, row: WorkflowDefinition
) -> tuple[WorkflowDefinition | None, str | None]:
    """``(the version to restore or None for the built-in, None)``, or
    ``(None, why not)`` when the platform may not revert *row*."""
    if row.replaced_id is None:
        if workflow_bindings.of_name(session, row.company_id, row.name):
            return None, "it replaced the built-in and a binding names it"
        return None, None
    previous = session.get(WorkflowDefinition, row.replaced_id)
    if (
        previous is None
        or previous.company_id != row.company_id
        or previous.name != row.name
        or previous.status != workflow_definitions.RETIRED
        or previous.activated_at is None
    ):
        return (
            None,
            "the version it replaced is no longer a retired version an Owner activated",
        )
    if not workflow_definitions.check(previous)["can_activate"]:
        return None, (
            f"v{previous.version} no longer passes the validator, its digest "
            "or the engine"
        )
    kind = workflow_measure.kind_of(previous.graph)
    for binding in workflow_bindings.of_name(session, row.company_id, row.name):
        if not workflow_bindings.kind_fits(binding.kind, kind):
            return None, f"v{previous.version} does not fit a binding's task kind"
    if (other := workflow_definitions.same_kind(session, previous)) is not None:
        return None, f"{other.name} v{other.version} is active for the same task kind"
    return previous, None


def _owners_told(session: Session, row: WorkflowDefinition, kind: str) -> None:
    notifications.notify(
        session,
        row.company_id,
        notifications.owners(session, row.company_id),
        kind,
        row.id,
        dedupe_key=f"{kind}:{row.id}",
    )


def _settle(
    session: Session,
    row: WorkflowDefinition,
    result: str,
    reasons: list[str],
    measurement: dict[str, Any],
) -> dict[str, Any]:
    """Record a result that changes nothing in force; audited."""
    row.measurement = {**measurement, "reasons": reasons}
    row.result, row.measured_at = result, _now()
    session.add(row)
    workflow_definitions.audit(
        session,
        row,
        workflow_definitions.PLATFORM,
        "workflow_measured",
        result=result,
        reasons=reasons,
        baseline=row.baseline,
        measurement=measurement,
    )
    if result == FLAGGED:
        _owners_told(session, row, "workflow_flagged")
    return {
        "name": row.name,
        "version": row.version,
        "result": result,
        "reasons": reasons,
    }


def decide(session: Session, row: WorkflowDefinition) -> dict[str, Any] | None:
    """Measure *row* and apply the verdict (committed); what was decided, or
    None while the window is open."""
    result, reasons, measurement = workflow_measure.measure(session, row)
    if result is None:
        row.measurement = measurement
        session.add(row)
        session.commit()
        return None
    if result != workflow_measure.REVERTED:
        outcome = _settle(session, row, result, reasons, measurement)
        session.commit()
        return outcome
    previous, why_not = restorable(session, row)
    if why_not is not None:
        outcome = _settle(
            session, row, FLAGGED, [*reasons, f"not reverted: {why_not}"], measurement
        )
        session.commit()
        return outcome
    workflow_definitions.revert(
        session, row, previous, measurement=measurement, reasons=reasons
    )
    _owners_told(session, row, "workflow_reverted")
    session.commit()
    return {
        "name": row.name,
        "version": row.version,
        "result": workflow_measure.REVERTED,
        "reasons": reasons,
        "restored_version": previous.version if previous else None,
    }


def evaluate(session: Session, company_id: int) -> list[dict[str, Any]]:
    """``decide`` for each pending version of the company; each on its own,
    so one that fails (logged, rolled back) never stops the others."""
    decided = []
    for row in pending(session, company_id):
        if not row.baseline:
            continue  # activated before slice 6: nothing to compare with
        try:
            outcome = decide(session, row)
        except Exception as exc:  # noqa: BLE001 - Measuring never blocks closing.
            session.rollback()
            logger.warning(
                "Workflow %s v%s not measured: %s", row.name, row.version, exc
            )
            continue
        if outcome is not None:
            decided.append(outcome)
    return decided


def describe(outcome: dict[str, Any]) -> str:
    """One line for the team about what the numbers said of a version."""
    who = f'Workflow "{outcome["name"]}" v{outcome["version"]}'
    reasons = "; ".join(outcome.get("reasons") or [])
    result = outcome["result"]
    if result == workflow_measure.REVERTED:
        back = outcome.get("restored_version")
        to = f"v{back} is active again" if back else "the built-in applies again"
        return (
            f"{who} is reverted by the numbers ({reasons}): {to} for tasks "
            "started from now; tasks already under it keep it."
        )
    if result == FLAGGED:
        return f"{who} is flagged to the Owners and stays in force ({reasons})."
    if result == workflow_measure.UNMEASURED:
        return f"{who} stays, unmeasured ({reasons})."
    return f"{who} is kept by the numbers."
