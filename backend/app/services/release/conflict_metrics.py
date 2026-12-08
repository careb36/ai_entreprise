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
  integration waits for a person (``tests_failed``, ``checks_failed``,
  ``incomplete``, ``error``, or a conflict on the same task branch again). A
  later conflict on another branch says nothing about this one; the
  integration after it does. ``running`` and ``pending`` are not settled. With no settled
  integration after it, the resolution is ``awaiting``; otherwise ``kept``.
- **Reverted:** each later integration of the sprint sends the committed
  resolutions' commits (``resolution_commits``) and the daemon answers, at
  the integrated commit, whether each is still in the branch's history and
  whether a later commit says it reverts it (``git revert``'s "This reverts
  commit <sha>"), kept in ``details["ancestry"]``. The latest observation
  decides: ``reverted`` (reverted, or no longer in the history: the branch
  was reset or recreated without it) or ``in_history``; a resolution no
  later integration observed, or whose commit the repository does not hold
  (``absent``), is ``unobserved``, never guessed. Residual: a revert written
  by hand, without git's message, reads as ``in_history``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from models.integration import SprintIntegration
from sqlmodel import Session, select

UNSETTLED = ("running", "pending")
PASSED = ("tests_passed", "untested")
HOLDING = ("tests_failed", "checks_failed", "incomplete", "error")
ATTEMPT_STATUSES = (
    "committed",
    "needs_person",
    "refused",
    "unusable",
    "failed",
    "checks_failed",
)
REVERTED_HOW = (
    "Observed by the daemon at each later integration of the sprint: whether "
    "the resolution commit is still in the branch's history, and whether a "
    "later commit says it reverts it. A revert written by hand without git's "
    "message is not seen."
)
# What the daemon may answer per commit (``sprint_integration.ancestry``).
ANCESTRY_STATES = ("in_history", "reverted", "not_in_history", "absent")
MAX_ANCESTRY = 50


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


def _committed(row: SprintIntegration) -> list[str]:
    """The commits of the row's committed DevOps resolutions, as the daemon observed them."""
    return [
        str(commit)
        for note in _entries(row, "resolutions")
        if note.get("status") == "committed"
        and isinstance(note.get("observed"), dict)
        and isinstance(commit := note["observed"].get("commit"), str)
        and commit
    ]


def resolution_commits(session: Session, sprint_id: int) -> list[str]:
    """The sprint's committed resolution commits, oldest first, for the daemon to check."""
    rows = session.exec(
        select(SprintIntegration)
        .where(SprintIntegration.sprint_id == sprint_id)
        .order_by(SprintIntegration.created_at, SprintIntegration.id)
    ).all()
    commits = [c for row in rows for c in _committed(row)]
    return list(dict.fromkeys(commits))[-MAX_ANCESTRY:]


def ancestry_details(reply: dict[str, Any]) -> dict[str, Any]:
    """The daemon's ``ancestry`` answer as kept on the row, only its known shape."""
    entries = reply.get("ancestry")
    if not isinstance(entries, list):
        return {}
    kept = [
        {
            k: e[k]
            for k in ("commit", "state", "reverted_by")
            if isinstance(e.get(k), str)
        }
        for e in entries[:MAX_ANCESTRY]
        if isinstance(e, dict) and e.get("state") in ANCESTRY_STATES
    ]
    return {"ancestry": kept, "ancestry_at": reply.get("commit")} if kept else {}


def _reverted(later: list[SprintIntegration], commit: str | None) -> str:
    """``reverted``, ``in_history`` or ``unobserved`` for a resolution commit."""
    for row in reversed(later):
        for entry in _entries(row, "ancestry"):
            if commit and entry.get("commit") == commit:
                state = entry.get("state")
                if state in ("reverted", "not_in_history"):
                    return "reverted"
                if state == "in_history":
                    return "in_history"
                if state == "absent":  # The latest says nothing: not guessed.
                    return "unobserved"
    return "unobserved"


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
    reverts = {"reverted": 0, "in_history": 0, "unobserved": 0}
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
                    commit = (note.get("observed") or {}).get("commit")
                    reverts[_reverted(sprint_rows[index + 1 :], commit)] += 1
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
        "reverted": {
            **reverts,
            "share": _share(
                reverts["reverted"], reverts["reverted"] + reverts["in_history"]
            ),
        },
        "reverted_how": REVERTED_HOW,
        "per_sprint": sorted(per_sprint, key=lambda s: s["sprint_id"]),
    }


def for_company(session: Session, company_id: int) -> dict[str, Any]:
    """The metrics of every integration the company recorded."""
    rows = session.exec(
        select(SprintIntegration).where(SprintIntegration.company_id == company_id)
    ).all()
    return compute(company_id, rows)


__all__ = ["ancestry_details", "compute", "for_company", "resolution_commits"]
