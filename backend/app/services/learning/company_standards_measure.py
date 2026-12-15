"""A company standards version measured by the board's numbers, flagged and
never reverted alone (issue #700, part 3; ``docs/archive/design/COMPANY_STANDARDS.md``
§8, §12 decisions 2 and 10).

A standard is a check, not a procedure, so it is not judged the way a
procedure is (``procedures.evaluate``):

- **What flags it.** The blocked share of the tasks pinned to the version,
  over the first ``MEASURE_AFTER_SPRINTS`` completed sprints after its
  activation, worse than the baseline by more than ``BLOCKED_TOLERANCE``
  (the company can no longer finish work); or the share of its deliveries
  whose ``company_standards`` check was ``unverifiable`` above the company's
  tolerance (default ``STANDARDS_UNVERIFIABLE_TOLERANCE``), judged only over
  at least ``STANDARDS_MIN_DELIVERIES`` deliveries since activation, so a
  handful of runs cannot trigger it. The tolerances are in ``procedures``,
  a protected module.
- **What never flags it: rework.** A stricter standard is expected to send
  more work back. Rework per task, the share of pinned tasks claimed
  delivered and not verified (``claim_gap_rate``), the standard findings per
  delivery (decision 10) and each standard's refutations are recorded on the
  measurement and shown, beside the two triggers, to the Owner (the
  Procedures page) and to the ScrumMaster's next retrospective
  (``retrospective_section``), labelled as information that never flags.
- **A version that only removes or loosens standards** (each of its
  standards is one of the version it replaced, at most with a ``blocking``
  severity lowered to ``finding``) is never flagged or kept by the numbers:
  it is ``owner_decision`` and the measurement is information.
- **Flagged, not reverted.** ``platform.company_standards_proposals.flag``
  records the flag, prepares the revert to the version it replaced as a
  draft and tells the Owners; only an Owner activates it (ISO/IEC
  27001:2022 A.8.32). ``kept`` once both windows were measured and neither
  trigger fired; fewer than the windows is a running measurement, never
  kept.

Only the platform's records are read: the Verifier's checks, the tasks'
pins and statuses. ``judge`` is pure.
"""

from __future__ import annotations

from typing import Any

from models import BacklogItem, Company, CompanyStandardSet
from sqlmodel import Session, select

from services.learning import procedures
from services.platform import company_standards_proposals as proposals
from services.platform import company_standards_setting as setting
from services.tasks import progress_snapshot, standard_findings, task_projection


def _comparable(standard: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in standard.items() if k != "severity"}


def loosens_only(new: list[dict], old: list[dict]) -> bool:
    """Pure: every standard of *new* is one of *old*, at most with its
    severity lowered from ``blocking`` to ``finding``; and *new* is not
    *old* unchanged (that is no change at all)."""
    by_id = {s.get("id"): s for s in old}
    lowered_or_removed = len(new) < len(old)
    for standard in new:
        before = by_id.get(standard.get("id"))
        if before is None or _comparable(before) != _comparable(standard):
            return False
        if standard.get("severity") != before.get("severity"):
            if (before.get("severity"), standard.get("severity")) != (
                "blocking",
                "finding",
            ):
                return False
            lowered_or_removed = True
    return lowered_or_removed


def judge(
    baseline: dict[str, Any],
    pinned: dict[str, Any] | None,
    rows: list[dict[str, Any]],
    tolerance: float,
    loosening: bool,
) -> tuple[str | None, list[str], dict[str, Any]]:
    """Pure: ``(result or None, reasons, measurement)`` from the baseline,
    the pinned tasks' numbers over the measured sprints (None before the
    window closed) and the version's deliveries."""
    count = len(rows)
    unverifiable = sum(1 for r in rows if r.get("outcome") == "unverifiable")
    share = round(unverifiable / count, 3) if count else 0.0
    refutations: dict[str, int] = {}
    for row in rows:
        for standard_id in row.get("failed") or []:
            refutations[standard_id] = refutations.get(standard_id, 0) + 1
    findings = sum(len(r.get("findings") or []) for r in rows)
    measurement: dict[str, Any] = {
        "deliveries": count,
        "unverifiable": unverifiable,
        "unverifiable_share": share,
        "unverifiable_tolerance": tolerance,
        "min_deliveries": procedures.STANDARDS_MIN_DELIVERIES,
        "standard_findings_per_delivery": round(findings / count, 3) if count else 0.0,
        "refutations": refutations,
        "pinned": pinned,
        "blocked_tolerance": procedures.BLOCKED_TOLERANCE,
        "loosens_only": loosening,
    }
    reasons: list[str] = []
    blocked_measured = bool(pinned and pinned.get("tasks") and baseline.get("tasks"))
    if (
        blocked_measured
        and pinned is not None
        and pinned["blocked_rate"]
        > baseline["blocked_rate"] + procedures.BLOCKED_TOLERANCE
    ):
        reasons.append(
            f"blocked share {pinned['blocked_rate']} over the baseline "
            f"{baseline['blocked_rate']} + {procedures.BLOCKED_TOLERANCE}"
        )
    deliveries_measured = count >= procedures.STANDARDS_MIN_DELIVERIES
    if deliveries_measured and share > tolerance:
        reasons.append(
            f"unverifiable share {share} over the tolerance {tolerance} "
            f"({unverifiable} of {count} deliveries)"
        )
    complete = blocked_measured and deliveries_measured
    if loosening:
        return ("owner_decision" if complete else None), [], measurement
    if reasons:
        return "flagged", reasons, measurement
    return ("kept" if complete else None), [], measurement


def pinned_numbers(session: Session, set_id: int, sprint_ids: list[int]) -> dict:
    """Rework per task, the blocked share and the claimed-not-verified share
    of the tasks pinned to *set_id* in *sprint_ids*; a blocked task waiting
    for a person to accept a high-risk delivery is not a failure (as
    ``procedures.board_metrics``). The claimed-not-verified share is read
    from the sprints' sealed progress (``progress_snapshot.claim_gap``)."""
    items = (
        list(
            session.exec(
                select(BacklogItem).where(
                    BacklogItem.sprint_id.in_(sprint_ids),  # type: ignore[attr-defined]
                    BacklogItem.company_standard_set_id == set_id,
                )
            ).all()
        )
        if sprint_ids
        else []
    )
    records = task_projection.records_for(session, items)
    tasks = len(items)
    rework = sum(records[i.id].rework_request_count() for i in items)
    blocked = sum(
        1
        for i in items
        if i.status == "blocked" and not records[i.id].awaits_risk_acceptance()
    )
    gap = (
        progress_snapshot.claim_gap(session, sprint_ids, [i.id for i in items])["gap"]
        if tasks
        else 0
    )
    return {
        "sprints": len(sprint_ids),
        "tasks": tasks,
        "rework_per_task": round(rework / tasks, 3) if tasks else 0.0,
        "blocked_rate": round(blocked / tasks, 3) if tasks else 0.0,
        "claim_gap_rate": round(gap / tasks, 3) if tasks else 0.0,
    }


def _baseline(session: Session, row: CompanyStandardSet) -> dict[str, Any]:
    """The numbers to beat: the sprints recorded at activation
    (``baseline["sprint_ids"]``, fixed then, so a sprint reopened later is
    still one of them) and their numbers, snapshotted at activation
    (``snapshot_baseline``). Only when that snapshot is missing (it failed, or
    the version predates it) are they computed here, from the same ids."""
    stored = dict(row.baseline or {})
    if "tasks" in stored:
        return stored
    if "sprint_ids" not in stored:
        # A version activated before the ids were recorded: from now on.
        completed = setting.completed_sprints(session, row.company_id)
        stored.setdefault("after_sprint_id", completed[-1] if completed else 0)
        stored["sprint_ids"] = [s for s in completed if s <= stored["after_sprint_id"]][
            -procedures.BASELINE_SPRINTS :
        ]
    stored.update(procedures.board_metrics(session, list(stored["sprint_ids"])))
    row.baseline = stored
    session.add(row)
    return stored


def snapshot_baseline(session: Session, row: CompanyStandardSet) -> dict[str, Any]:
    """Right after activation: the baseline sprints' numbers, kept on the
    version so later changes to those sprints never move the baseline."""
    stored = _baseline(session, row)
    session.commit()
    return stored


def measure(session: Session, row: CompanyStandardSet) -> tuple[str | None, list, dict]:
    """``judge`` over the platform's records for the version *row*."""
    baseline = _baseline(session, row)
    after = procedures.completed_sprint_ids(
        session, row.company_id, baseline["after_sprint_id"]
    )
    window = after[: procedures.MEASURE_AFTER_SPRINTS]
    pinned = (
        pinned_numbers(session, row.id, window)
        if len(window) >= procedures.MEASURE_AFTER_SPRINTS
        else None
    )
    rows = standard_findings.of_version(
        session, row.company_id, row.id, row.activated_at
    )
    tolerance = proposals.tolerance_of(
        session.get(Company, row.company_id),
        procedures.STANDARDS_UNVERIFIABLE_TOLERANCE,
    )
    previous = (
        session.get(CompanyStandardSet, row.supersedes_id)
        if row.supersedes_id
        else None
    )
    loosening = previous is not None and loosens_only(
        (row.parsed or {}).get("standards") or [],
        (previous.parsed or {}).get("standards") or [],
    )
    return judge(baseline, pinned, rows, tolerance, loosening)


def evaluate(session: Session, company_id: int) -> list[dict[str, Any]]:
    """Measure the company's version in force, flag it or settle it; what
    happened, for the team's message (empty when nothing was decided)."""
    row = setting.in_force(session, company_id)
    if row is None or row.result is not None:
        return []
    result, reasons, measurement = measure(session, row)
    if result == "flagged":
        draft = proposals.flag(session, row, measurement, reasons)
        return [
            {
                "version": row.version,
                "result": result,
                "reasons": reasons,
                "revert_draft": draft.version if draft is not None else None,
            }
        ]
    proposals.measured(session, row, measurement, result)
    session.commit()
    if result is None:
        return []
    return [{"version": row.version, "result": result, "reasons": []}]


def describe(outcome: dict[str, Any]) -> str:
    """One line for the team about what the numbers said of a version."""
    version = outcome["version"]
    if outcome["result"] == "flagged":
        revert = outcome.get("revert_draft")
        then = (
            f"its revert waits as draft v{revert} for an Owner"
            if revert
            else "there is no earlier version; an Owner may deactivate it"
        )
        return (
            f"Company standards v{version} are flagged to the Owners "
            f"({'; '.join(outcome['reasons'])}); {then}. Nothing changed in force."
        )
    if outcome["result"] == "owner_decision":
        return (
            f"Company standards v{version} only remove or loosen standards: "
            "the numbers do not keep or flag them, the Owner decided."
        )
    return f"Company standards v{version} are kept by the numbers."


def retrospective_section(
    version: int, result: str | None, measurement: dict[str, Any] | None
) -> str:
    """Pure: the version in force's numbers for the ScrumMaster's
    retrospective (§8): the two triggers against their tolerances, then the
    numbers that never flag a version (rework, claimed-not-verified, findings
    and each standard's refutations). All the platform's observations; empty
    before the version was measured."""
    if not measurement:
        return ""
    m = measurement
    heading = (
        f"\n\n## Company standards v{version}: the platform's numbers "
        f"({result or 'still measuring'})"
    )
    unverifiable = (
        f"- Unverifiable deliveries: {m.get('unverifiable', 0)} of "
        f"{m.get('deliveries', 0)} (share {m.get('unverifiable_share', 0)}, "
        f"tolerance {m.get('unverifiable_tolerance')}, judged from "
        f"{m.get('min_deliveries')} deliveries)"
    )
    lines = [heading, unverifiable]
    pinned = m.get("pinned") or None
    if pinned:
        lines.append(
            f"- Blocked share of its {pinned.get('tasks', 0)} pinned tasks: "
            f"{pinned.get('blocked_rate', 0)} (tolerance "
            f"{m.get('blocked_tolerance')} over the baseline)"
        )
    else:
        lines.append("- Blocked share: not measured yet (two sprints after activation)")
    lines.append("Information only; these never flag a version:")
    if pinned:
        lines.append(f"- Rework per pinned task: {pinned.get('rework_per_task', 0)}")
        if "claim_gap_rate" in pinned:
            lines.append(
                "- Pinned tasks claimed delivered and not verified: "
                f"{pinned['claim_gap_rate']}"
            )
    lines.append(
        "- Standard findings per delivery: "
        f"{m.get('standard_findings_per_delivery', 0)}"
    )
    refutations = m.get("refutations") or {}
    lines.append(
        "- Refutations per standard: "
        + (
            ", ".join(f"{k} {v}" for k, v in sorted(refutations.items()))
            if refutations
            else "none"
        )
    )
    return "\n".join(lines)
