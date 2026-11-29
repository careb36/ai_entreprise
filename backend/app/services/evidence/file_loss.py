"""The Verifier's two loss guards wired into one helper (issue #782).

``tests_removed`` counts test definitions a delivery lost; ``file_shrink``
counts whole-file rewrites that removed most of a file. Both records are
reasons for a person: their checks carry the evidence for review and their
``hold_reason`` raises the ``risk_tier`` check to ``high``
(``risk.held_for_a_person``). One case is the Developer's mistake instead:
tests lost only by a whole-file rewrite of a test file, in a task whose text
does not ask to remove tests, refute ``tests_removed`` and the delivery gate
sends the delivery back with their names (``tests_removed``, ``sent_back``). This module pairs the two so the
Verifier's body stays under its line limit and neither guard is forgotten
when the other changes.

It imports only ``tests_removed`` and ``file_shrink`` and nothing that calls
the daemon, the loop, the tools or a producer.
"""

from __future__ import annotations

from typing import Any

from models.agent_run import AgentRun
from sqlmodel import Session

from services.evidence import file_shrink, tests_removed


def checks_and_holds(
    session: Session, run: AgentRun, evidence: dict | None
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """The ``tests_removed`` and ``file_shrink`` checks, and their hold reasons.

    Each check reads only the daemon's recorded evidence and the run's backlog
    item: ``tests_removed`` uses ``born_in_task`` to excuse test names the
    task's earlier versions added and the task's subject to tell a test the
    task asks to remove from one rewritten from memory, ``file_shrink`` reads the task's subject and
    the paths those earlier versions created. A ``None`` check becomes no
    entry; a check whose ``hold_reason`` is empty contributes no hold. The
    hold reasons travel as ``(reason, area)`` pairs for ``risk.held_for_a_person``,
    so a shrink holds with area ``files`` and a lost test with area ``tests``.
    """
    subject = file_shrink.task_subject(session, run)
    lost_tests = tests_removed.check(
        evidence, tests_removed.born_in_task(session, run), subject
    )
    shrunk_files = file_shrink.check(
        evidence,
        file_shrink.shrunk_by_task(subject),
        file_shrink.created_in_task(session, run),
    )

    checks = [c for c in (lost_tests, shrunk_files) if c]
    holds: list[tuple[str, str]] = []
    if reason := tests_removed.hold_reason(lost_tests):
        holds.append((reason, tests_removed.HOLD_AREA))
    if reason := file_shrink.hold_reason(shrunk_files):
        holds.append((reason, file_shrink.HOLD_AREA))
    return checks, holds


__all__ = ["checks_and_holds"]
