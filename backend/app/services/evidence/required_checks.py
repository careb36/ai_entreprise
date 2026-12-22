"""What a delivery must show, decided before reading what it happened to show.

On 2026-11-20 the factory's own company held 66 verifications and none of
them contained a test run (issue #766, ``docs/design/target/01-verification.md``).
With ``DELIVERY_TESTS_ENABLED`` off the delivery wrote no ``test_run``, the
Verifier added ``tests_run`` only when ``test_run`` was present, and
``aggregate_verdict`` looked only at the checks present: a missing check read
as a passed one, and a delivery whose files existed and whose imports
resolved was ``verified``. POSITIONING's rule 3 ("``unverifiable`` is a real
verdict") was broken by omission.

``missing`` closes that: from the paths the delivery changes, it decides which
checks the delivery requires, and returns each required check that did not
run as ``unverifiable`` with the reason. The verdict is then computed over
the full list (the aggregation rule itself is unchanged).

Policy ``v1``: a delivery that changes code (any path that is not
documentation) requires an observation of tests: the platform's own run
(``tests_run``), the suites of the folders it wrote in when the root has
none (``suites_ran``), or an independent CI conclusion (``evidence["ci"]``). An
agent's report of its own test run is a claim and never satisfies it.

Policy ``v2`` (issue #782) adds ``static_checks``: when the delivery
recorded the lint and type-check runs it had to make
(``evidence["static_expected"]``, written from the stack profile before any
of them ran, ``loop/delivery_static.py``), each one missing from
``command_runs`` is unverifiable. How a run ended is ``required_commands``'s
to judge; this only says that it ran. A platform autofix whose changes
stayed on disk without a commit (``evidence["autofix"]["not_committed"]``,
``loop/delivery_autofix.py``) is unverifiable too (``autofix_committed``):
the tests judged files the task's branch does not hold.

Policy ``v3`` (issue #957) requires no other check, and the verdict asks for
one more thing: ``verified`` needs at least one check that rests on an
observation the platform made (``verdict_basis.settle``).

Policy ``v4`` (issue #975) requires no other check either: a test run that
exited 0 is ``unverifiable`` when no test passed and the delivery changes
code, and is no observation of the tests when its count is not known
(``test_counts``).

Policy ``v5`` (issue #981) requires no other check: an acceptance test that
passes before anyone implemented its criterion refutes the task that wrote it
(once) in a project with no code, and may hold it for a person in one with code
(``criteria_tests``).

Policy ``v6`` (issue #997) requires no other check and changes no outcome:
each check that can pass with nothing to compare records whether it did
(``nothing_to_check``, ``contracts/verdict_gaps``). A row of an earlier policy
does not say.

Policy ``v7`` requires no other check and changes two outcomes. An independent
CI conclusion the platform read is a check of its own (``ci_conclusion``): a
failed one refutes the run whether or not the producer claimed anything about
tests. And a check that had nothing to compare no longer counts towards
``verified`` (``verdict_basis``). A run judged again under it may get another
verdict than its earlier record, which stays as it was.

Pure: no database, no I/O. ``policy`` returns what was required, so the
verification row says which rule produced its verdict.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from services.contracts.verdicts import VERDICT_UNVERIFIABLE

POLICY_VERSION = "v7"
TESTS_RUN = "tests_run"
STATIC_CHECKS = "static_checks"
AUTOFIX_COMMITTED = "autofix_committed"
DOC_SUFFIXES = frozenset({".md", ".markdown", ".rst", ".txt", ".adoc"})
DOC_NAMES = frozenset({"LICENSE", "NOTICE", "AUTHORS", "CODEOWNERS"})
SHOWN_PATHS = 5


def is_documentation(path: str) -> bool:
    """A path whose change needs no test run: prose, not code."""
    name = PurePosixPath(path).name
    return name in DOC_NAMES or PurePosixPath(path).suffix.lower() in DOC_SUFFIXES


def code_paths(paths: list[str]) -> list[str]:
    """The paths that are code, in order, without repeats."""
    seen: dict[str, None] = {}
    for path in paths:
        if isinstance(path, str) and path and not is_documentation(path):
            seen.setdefault(path, None)
    return list(seen)


def _ci_observed(evidence: dict[str, Any]) -> bool:
    ci = evidence.get("ci")
    return isinstance(ci, dict) and bool(ci.get("conclusion"))


def suites_ran(evidence: dict[str, Any] | None) -> bool:
    """Whether the daemon ran a folder's suite for this delivery: in a
    repository whose root has no suite of its own, the folders' suites are
    its tests (``command_runs``, kind ``suite``; judged by
    ``required_commands``). A suite that could not run has no exit status
    and does not count."""
    for record in (evidence or {}).get("command_runs") or []:
        if (
            isinstance(record, dict)
            and record.get("kind") == "suite"
            and (isinstance(record.get("exit_code"), int) or record.get("timed_out"))
        ):
            return True
    return False


def _static_expected(evidence: dict[str, Any] | None) -> list[dict[str, Any]]:
    expected = (evidence or {}).get("static_expected")
    return (
        [e for e in expected if isinstance(e, dict)]
        if isinstance(expected, list)
        else []
    )


def static_not_run(evidence: dict[str, Any] | None) -> list[str]:
    """Each expected static check with no recorded run, as ``check in folder/``."""
    ran = {
        (record.get("folder") or "", record.get("check"))
        for record in (evidence or {}).get("command_runs") or []
        if isinstance(record, dict) and record.get("kind") == "static"
    }
    return [
        f"{e.get('check')} in {e.get('folder') or '.'}/"
        for e in _static_expected(evidence)
        if (e.get("folder") or "", e.get("check")) not in ran
    ]


def required(paths: list[str], evidence: dict[str, Any] | None = None) -> list[str]:
    """The checks a delivery that changes *paths* requires."""
    if not code_paths(paths):
        return []
    return [TESTS_RUN] + ([STATIC_CHECKS] if _static_expected(evidence) else [])


def missing(
    paths: list[str], evidence: dict[str, Any] | None, checks: list[dict]
) -> list[dict]:
    """Each required check that did not run, as ``unverifiable`` with the reason."""
    evidence = evidence or {}
    present = {check.get("name") for check in checks}
    added: list[dict] = []
    if (
        TESTS_RUN in required(paths)
        and TESTS_RUN not in present
        and not _ci_observed(evidence)
        and not suites_ran(evidence)
    ):
        code = code_paths(paths)
        shown = ", ".join(code[:SHOWN_PATHS]) + (
            f" and {len(code) - SHOWN_PATHS} more" if len(code) > SHOWN_PATHS else ""
        )
        added.append(
            {
                "name": TESTS_RUN,
                "outcome": VERDICT_UNVERIFIABLE,
                "observation": (
                    "not run: no test observation for a delivery that "
                    f"changes code ({shown})"
                ),
                "required": True,
            }
        )
    if STATIC_CHECKS in required(paths, evidence) and (
        gone := static_not_run(evidence)
    ):
        added.append(
            {
                "name": STATIC_CHECKS,
                "outcome": VERDICT_UNVERIFIABLE,
                "observation": f"not run: {', '.join(gone[:SHOWN_PATHS])}",
                "required": True,
            }
        )
    autofix = (
        evidence.get("autofix") if isinstance(evidence.get("autofix"), dict) else {}
    )
    if autofix.get("not_committed"):
        added.append(
            {
                "name": AUTOFIX_COMMITTED,
                "outcome": VERDICT_UNVERIFIABLE,
                "observation": (
                    "the platform's autofix changed files it could not commit "
                    f"({autofix['not_committed']}): the tests judged files the "
                    f"branch does not hold ({', '.join((autofix.get('fixed') or [])[:SHOWN_PATHS])})"
                ),
                "required": True,
            }
        )
    return added


def policy(paths: list[str], evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    """What was required of this delivery, for the verification row."""
    return {"version": POLICY_VERSION, "required": required(paths, evidence)}
