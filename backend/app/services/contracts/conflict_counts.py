"""Merge-conflict metrics computed from recorded integrations, as pure functions (issue #781, point 7).

The numbers ``services/release/conflict_metrics.py`` serves and the
procedure round keeps or reverts a resolver procedure on
(``services/loop/worker/resolver_round.py``): moved here so both read the same
computation (contracts may be imported by every context). A row is anything
with the ``Any`` attributes it reads (``sprint_id``,
``status``, ``conflict``, ``details``, ``created_at``, ``id``); nothing here
reads a database, and nothing decides.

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
- **Reverted:** the latest ``details["ancestry"]`` observation of a later
  integration of the sprint decides: ``reverted`` (reverted, or no longer in
  the history) or ``in_history``; a resolution no later integration
  observed, or whose commit the repository does not hold (``absent``), is
  ``unobserved``, never guessed.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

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


def entries(row: Any, key: str) -> list[dict[str, Any]]:
    value = (row.details or {}).get(key)
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _branch_key(entry: dict[str, Any] | None) -> str | None:
    entry = entry or {}
    if entry.get("task_id") is not None:
        return f"task:{entry['task_id']}"
    if entry.get("branch"):
        return f"branch:{entry['branch']}"
    return None


def _outcome(later: list[Any], key: str | None) -> str:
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


def _reverted(later: list[Any], commit: str | None) -> str:
    """``reverted``, ``in_history`` or ``unobserved`` for a resolution commit."""
    for row in reversed(later):
        for entry in entries(row, "ancestry"):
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


def compute(company_id: int, rows: Iterable[Any]) -> dict[str, Any]:
    """The metrics of *rows* (any order); pure, so it is tested without a database."""
    ordered = sorted(rows, key=lambda r: (r.created_at, r.id or 0))
    by_sprint: dict[int, list[Any]] = {}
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
            for note in entries(row, "resolutions"):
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
            for entry in entries(row, "resolved"):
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


def agent_shares(metrics: dict[str, Any]) -> dict[str, Any]:
    """The numbers a resolver procedure is judged on, from ``compute``'s result.

    ``attempts`` (every DevOps attempt), ``committed_share`` (committed of
    those), ``held_share`` (held of the settled committed ones) and
    ``reverted_share`` (reverted of the observed ones): ``None`` when there is
    nothing to divide by, never a guess.
    """
    attempts = sum((metrics.get("agent_attempts") or {}).values())
    agent = metrics.get("agent_resolutions") or {}
    return {
        "attempts": attempts,
        "committed_share": _share(agent.get("committed", 0), attempts),
        "held_share": agent.get("held_share"),
        "reverted_share": (metrics.get("reverted") or {}).get("share"),
        "conflicts": metrics.get("conflicts", 0),
        "resolved_without_person_share": metrics.get("resolved_without_person_share"),
    }


__all__ = ["agent_shares", "compute", "entries"]
