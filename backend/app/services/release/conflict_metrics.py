"""A company's merge-conflict metrics, measured from its recorded integrations (issue #781, point 7).

The computation is pure and lives in ``services/contracts/conflict_counts.py``
(the procedure round reads it too, to keep or revert a resolver procedure);
this module reads the rows and keeps the daemon's ancestry answer.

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

from typing import Any

from models.integration import SprintIntegration
from sqlmodel import Session, select

from services.contracts.conflict_counts import REVERTED_HOW, compute, entries

# What the daemon may answer per commit (``sprint_integration.ancestry``).
ANCESTRY_STATES = ("in_history", "reverted", "not_in_history", "absent")
MAX_ANCESTRY = 50


def _committed(row: SprintIntegration) -> list[str]:
    """The commits of the row's committed DevOps resolutions, as the daemon observed them."""
    return [
        str(commit)
        for note in entries(row, "resolutions")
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
    listed = reply.get("ancestry")
    if not isinstance(listed, list):
        return {}
    kept = [
        {
            k: e[k]
            for k in ("commit", "state", "reverted_by")
            if isinstance(e.get(k), str)
        }
        for e in listed[:MAX_ANCESTRY]
        if isinstance(e, dict) and e.get("state") in ANCESTRY_STATES
    ]
    return {"ancestry": kept, "ancestry_at": reply.get("commit")} if kept else {}


def for_company(session: Session, company_id: int) -> dict[str, Any]:
    """The metrics of every integration the company recorded."""
    rows = session.exec(
        select(SprintIntegration).where(SprintIntegration.company_id == company_id)
    ).all()
    return compute(company_id, rows)


__all__ = [
    "REVERTED_HOW",
    "ancestry_details",
    "compute",
    "for_company",
    "resolution_commits",
]
