"""A company's merge-conflict metrics, measured from its recorded integrations (issue #781, point 7).

Every number below is read from ``SprintIntegration`` rows: what git and the
daemon answered, and the daemon's verdict on each DevOps resolution
(``details["resolutions"]``, ``conflict_resolution``). No agent's message is
counted as a result, so a procedure change to the resolver can be kept or
reverted on these numbers (2026-10-18 amendment).

- **Conflicts:** distinct ``(sprint, task branch)`` pairs git could not merge
  on its own: a row stopped at ``conflict``, a DevOps attempt, or a
  deterministic resolution (``details["resolved"]``, when recorded). The same
  branch integrated again while its conflict waits counts once.
- **Resolved without a person:** conflicts with a ``committed`` DevOps
  resolution or a deterministic one.
- **Held:** a committed DevOps resolution whose sprint's next settled
  integration waits for a person (``tests_failed``, ``incomplete``,
  ``error``, or a conflict on the same task branch again). A later conflict
  on another branch says nothing about this one; the integration after it
  does. ``running`` and ``pending`` are not settled. With no settled
  integration after it, the resolution is ``awaiting``; otherwise ``kept``.
- **Reverted:** ``unmeasured``. It would need to know whether the resolution
  commit is still an ancestor of a later integration commit, and git's
  ancestry is not recorded on the rows; it is never guessed.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from models.integration import SprintIntegration
from sqlmodel import Session, select

UNSETTLED = ("running", "pending")
PASSED = ("tests_passed", "untested")
HOLDING = ("tests_failed", "incomplete", "error")
ATTEMPT_STATUSES = (
    "committed",
    "needs_person",
    "refused",
    "unusable",
    "failed",
    "checks_failed",
)
REVERTED_UNMEASURED = (
    "Whether a resolution commit is still an ancestor of a later integration "
    "commit is not recorded, so reverts are not measured."
)


def _entries(row: SprintIntegration, key: str) -> list[dict[str, Any]]:
    value = (row.details or {}).get(key)
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _branch_key(entry: dict[str, Any] | None) -> str | None:
    entry = entry or {}
    if entry.get("task_id") is not None:
        return f"task:{entry['task_id']}"
    if entry.get("branch"):
        return f"branch:{entry['branch']}"
    return None


def _outcome(later: list[SprintIntegration], key: str | None) -> str:
    """``held``, ``kept`` or ``awaiting`` for a resolution committed before *later*."""
    for row in later:
        if row.status in UNSETTLED:
            continue
        if row.status in PASSED:
            return "kept"
        if row.status in HOLDING:
            return "held"
        if row.status == "conflict":
            if key is not None and _branch_key(row.conflict) == key:
                return "held"
            continue
    return "awaiting"


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def compute(company_id: int, rows: Iterable[SprintIntegration]) -> dict[str, Any]:
    """The metrics of *rows* (any order); pure, so it is tested without a database."""
    ordered = sorted(rows, key=lambda r: (r.created_at, r.id or 0))
    by_sprint: dict[int, list[SprintIntegration]] = {}
    for row in ordered:
        by_sprint.setdefault(row.sprint_id, []).append(row)

    attempts = dict.fromkeys(ATTEMPT_STATUSES, 0)
    outcomes = {"held": 0, "kept": 0, "awaiting": 0}
    deterministic = 0
    per_sprint = []
    for sprint_id, sprint_rows in by_sprint.items():
        conflicts: set[str] = set()
        resolved: set[str] = set()
        anonymous = anonymous_resolved = 0
        for index, row in enumerate(sprint_rows):
            if row.status == "conflict":
                key = _branch_key(row.conflict)
                if key is None:
                    anonymous += 1
                else:
                    conflicts.add(key)
            for note in _entries(row, "resolutions"):
                status = note.get("status")
                if status in attempts:
                    attempts[status] += 1
                key = _branch_key(note) or _branch_key(row.conflict)
                if key is not None:
                    conflicts.add(key)
                if status == "committed":
                    if key is not None:
                        resolved.add(key)
                    outcomes[_outcome(sprint_rows[index + 1 :], key)] += 1
            for entry in _entries(row, "resolved"):
                deterministic += 1
                key = _branch_key(entry)
                if key is None:
                    anonymous += 1
                    anonymous_resolved += 1
                else:
                    conflicts.add(key)
                    resolved.add(key)
        per_sprint.append(
            {
                "sprint_id": sprint_id,
                "integrations": len(sprint_rows),
                "conflicts": len(conflicts) + anonymous,
                "resolved_without_person": len(resolved & conflicts)
                + anonymous_resolved,
            }
        )

    conflicts_total = sum(s["conflicts"] for s in per_sprint)
    resolved_total = sum(s["resolved_without_person"] for s in per_sprint)
    settled = outcomes["held"] + outcomes["kept"]
    return {
        "company_id": company_id,
        "measured_from": "sprint_integrations",
        "sprints_integrated": len(per_sprint),
        "conflicts": conflicts_total,
        "conflicts_per_sprint": _share(conflicts_total, len(per_sprint)),
        "resolved_without_person": resolved_total,
        "resolved_without_person_share": _share(resolved_total, conflicts_total),
        "deterministic_resolutions": deterministic,
        "agent_attempts": attempts,
        "agent_resolutions": {
            **outcomes,
            "committed": attempts["committed"],
            "held_share": _share(outcomes["held"], settled),
        },
        "reverted": "unmeasured",
        "reverted_why": REVERTED_UNMEASURED,
        "per_sprint": sorted(per_sprint, key=lambda s: s["sprint_id"]),
    }


def for_company(session: Session, company_id: int) -> dict[str, Any]:
    """The metrics of every integration the company recorded."""
    rows = session.exec(
        select(SprintIntegration).where(SprintIntegration.company_id == company_id)
    ).all()
    return compute(company_id, rows)


__all__ = ["compute", "for_company"]
