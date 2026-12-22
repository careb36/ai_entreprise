"""The Verifier's guards that hold a delivery for a person, in one helper (issue #782).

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

``test_harness`` (what the delivery changed of how its own tests run) joins
them for the same reason: it holds, and never refutes. So does the hold of
``criteria_tests`` on acceptance tests that already pass before anyone
implemented their criteria, and that of ``planted_faults`` on tests that
notice no fault in the code.

It imports only those guards and ``out_of_scope``, and nothing that calls
the daemon, the loop, the tools or a producer. ``out_of_scope`` reads the task's
title and description and the acceptance criteria the task covers
(``scope_text``), read from the specification row: what the task asks for is
also what its criteria say.
"""

from __future__ import annotations

from typing import Any

from models import BacklogItem, Sprint
from models.agent_run import AgentRun
from models.specification import Specification
from sqlmodel import Session

from services.evidence import (
    criteria_tests,
    file_shrink,
    out_of_scope,
    planted_faults,
    test_harness,
    tests_removed,
)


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
    so a shrink holds with area ``files``, a lost test with area ``tests`` and a
    large deletion the task does not mention (``out_of_scope``) with area ``scope``.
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

    # A file already held as shrunk is not judged again for its deletions.
    shrunk = {s.get("path") for s in (shrunk_files or {}).get("shrinks") or []}
    rest = {
        **(evidence or {}),
        "workspace_writes": [
            w
            for w in (evidence or {}).get("workspace_writes") or []
            if not (isinstance(w, dict) and w.get("path") in shrunk)
        ],
    }
    unasked = out_of_scope.check(rest, scope_text(session, run, subject))

    # What the delivery changed of how its own tests run (``test_harness``).
    harness = test_harness.check(evidence, test_harness.attempts_in_place(session, run))
    # Whether the criteria's tests notice a fault in the delivered code.
    faults = planted_faults.check(evidence)
    checks = [c for c in (lost_tests, harness, faults, shrunk_files, unasked) if c]
    holds: list[tuple[str, str]] = []
    if reason := tests_removed.hold_reason(lost_tests):
        holds.append((reason, tests_removed.HOLD_AREA))
    if reason := test_harness.hold_reason(harness):
        holds.append((reason, test_harness.HOLD_AREA))
    # Acceptance tests that all pass before their implementation: the check is
    # the Verifier's own (``check_criteria``), only its hold is added here.
    early = criteria_tests.check_criteria(evidence or {})
    if reason := criteria_tests.hold_reason(early):
        holds.append((reason, criteria_tests.HOLD_AREA))
    if reason := planted_faults.hold_reason(faults):
        holds.append((reason, criteria_tests.HOLD_AREA))
    if reason := file_shrink.hold_reason(shrunk_files):
        holds.append((reason, file_shrink.HOLD_AREA))
    if reason := out_of_scope.hold_reason(unasked):
        holds.append((reason, out_of_scope.HOLD_AREA))
    return checks, holds


def scope_text(session: Session, run: AgentRun, subject: str | None) -> str | None:
    """The task's subject and the text of the acceptance criteria it covers
    (each covered criterion's requirement title and description, and its
    given, when and then). Only the subject without a specification."""
    ref = run.external_ref or ""
    prefix = file_shrink.TASK_REF
    if not ref.startswith(prefix) or not ref[len(prefix) :].isdigit():
        return subject
    item = session.get(BacklogItem, int(ref[len(prefix) :]))
    covers = getattr(item, "covers", None)
    sprint = session.get(Sprint, item.sprint_id) if item is not None else None
    spec_id = getattr(sprint, "specification_id", None)
    spec = session.get(Specification, spec_id) if spec_id else None
    if not isinstance(covers, list) or not covers or spec is None:
        return subject
    wanted = {str(c) for c in covers}
    parts = [subject or ""]
    for req in spec.requirements or []:
        if not isinstance(req, dict):
            continue
        criteria = [
            c
            for c in req.get("criteria") or []
            if isinstance(c, dict) and str(c.get("id")) in wanted
        ]
        if not criteria:
            continue
        parts += [str(req.get("title") or ""), str(req.get("description") or "")]
        for c in criteria:
            parts += [str(c.get(k) or "") for k in ("given", "when", "then")]
    return " ".join(p for p in parts if p) or None


__all__ = ["checks_and_holds", "scope_text"]
