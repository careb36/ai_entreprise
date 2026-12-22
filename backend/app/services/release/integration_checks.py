"""The checks on a sprint's merged tree, each its own observation (issue #781, point 4).

A clean merge, or a conflict resolution the daemon verified, can still break
the project: two tasks that never touched the same lines may not type check
together (a semantic conflict). The integration runs, at the integrated
commit, the project's test command and the folders' suites, and now the
folders' ``lint`` and ``typecheck`` commands as well, the ones the company
set or the project's own files declare (``loop/delivery_static.runs``),
judged on the files the daemon saw the sprint change against its base
(``vscode-daemon/sprint_integration.changed_files``), as reviewdog's
``-filter-mode=file`` does: an error in one of those files fails the check;
errors only in other files are compared with the same check at the base
(``integration_baseline``): one the base did not have fails the check, the
others pass with a note, as do all of them when the base could not be
checked. Each run is the daemon's exit
status and the output the backend hashed, kept in ``test_run["command_runs"]``
(kind ``static``, ``check``); an agent's word about it is never read.

A failed suite is ``tests_failed``, unless every test failing at the
integrated commit already failed at the base, in a file the sprint did not
change, by test id from a JUnit report the daemon read back
(``suite_baseline``); a suite that exited 0 without one passing test is
``untested`` (``evidence/test_counts``); a suite that passed (or was so excused) with a failed
type check or lint is ``checks_failed``. Both wait for a person: the
integration is not published on its own, approved or merged locally.
"""

from __future__ import annotations

from typing import Any

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE
from services.evidence import command_runs, test_counts
from services.release import integration_baseline, suite_baseline

STATIC = "static"
# What a record is called on the page: the static check's own name, else its kind.
_KIND_CHECK = {"suite": "tests", "every_delivery": "check", "install": "install"}
# What the page shows of the same check at the base (``integration_baseline``).
_BASELINE_SHOWN = ("commit", "outcome", "exit_code", "new_count", "output_sha256")
NO_CHANGED_FILES = (
    "the daemon did not report the files the sprint changed (an older daemon): "
    "the type check and the lint were not run on the merged tree"
)


def _records(test_run: dict[str, Any] | None) -> list[dict[str, Any]]:
    runs = (test_run or {}).get("command_runs")
    return [r for r in runs if isinstance(r, dict)] if isinstance(runs, list) else []


def suite_failed(test_run: dict[str, Any] | None) -> bool:
    """Whether a folder's suite or a required command (not a static check) failed."""
    return command_runs.failed(
        {"command_runs": [r for r in _records(test_run) if r.get("kind") != STATIC]}
    )


def static_failed(test_run: dict[str, Any] | None) -> bool:
    """Whether the type check or the lint found an error in a file the sprint
    changed, or one in another file that the base did not have."""
    return any(
        _static_outcome(r)[0] == VERDICT_REFUTED
        for r in _records(test_run)
        if r.get("kind") == STATIC
    )


def status(test_run: dict[str, Any] | None) -> str:
    """The integration's status from its checks, once it merged completely:
    ``tests_failed``, ``checks_failed``, ``tests_passed`` or ``untested``."""
    test_run = test_run or {}
    code = test_run.get("exit_code")
    excused = suite_baseline.excused(test_run)
    failed = isinstance(code, int) and code != 0 and not excused
    if test_run.get("timed_out") or failed or suite_failed(test_run):
        return "tests_failed"
    if static_failed(test_run):  # Type check or lint (#781).
        return "checks_failed"
    if code == 0 and test_counts.none_passed(test_run):
        return "untested"  # Every test skipped, or none: nothing was tested.
    return "tests_passed" if code == 0 or excused else "untested"


def _static_outcome(record: dict[str, Any]) -> tuple[str, str]:
    """A static run's outcome and sentence, with what the base run adds."""
    outcome, text = command_runs.outcome_of(record)
    added = integration_baseline.sentence(record)
    if integration_baseline.failed(record):
        return VERDICT_REFUTED, f"{text}; {added}"
    return outcome, f"{text}; {added}" if added else text


def _root(test_run: dict[str, Any]) -> dict[str, Any] | None:
    """The project's own test command, when it ran as itself."""
    command = test_run.get("command")
    if not command or test_run.get("summary_of") == "command_runs":
        return None
    code = test_run.get("exit_code")
    if test_run.get("timed_out"):
        outcome, text = VERDICT_REFUTED, f"`{command}` did not finish in time"
    elif isinstance(code, int) and not isinstance(code, bool):
        excused = suite_baseline.excused(test_run)
        outcome = "pass" if code == 0 or excused else VERDICT_REFUTED
        text = f"`{command}` exited {code}"
        if code == 0:
            said = test_counts.judge(test_run, None, f"`{command}`")
            outcome, text = said["outcome"], said["observation"]
        added = suite_baseline.sentence(test_run)
        text = f"{text}; {added}" if added else text
    else:
        outcome = VERDICT_UNVERIFIABLE
        text = f"`{command}` not run: {test_run.get('reason') or 'no exit status'}"
    return {
        "check": "tests",
        "folder": "",
        "command": command,
        "exit_code": code,
        "outcome": outcome,
        "observation": text,
    }


def summary(test_run: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Each check on the merged tree as the page shows it: ``check`` (tests,
    lint, typecheck, check), folder, command, exit status, ``outcome`` and the
    backend's sentence about it. Empty when nothing ran."""
    test_run = test_run or {}
    rows = [r for r in [_root(test_run)] if r]
    for record in _records(test_run):
        kind = record.get("kind")
        check = record.get("check") if kind == STATIC else _KIND_CHECK.get(kind, kind)
        outcome, text = (
            _static_outcome(record)
            if kind == STATIC
            else command_runs.outcome_of(record)
        )
        baseline = record.get("baseline")
        rows.append(
            {
                "check": str(check or "check"),
                "folder": record.get("folder") or "",
                "command": record.get("command"),
                "exit_code": record.get("exit_code"),
                "outcome": outcome,
                "observation": text,
                "output_sha256": record.get("output_sha256"),
                **(
                    {"baseline": {k: baseline.get(k) for k in _BASELINE_SHOWN}}
                    if isinstance(baseline, dict)
                    else {}
                ),
            }
        )
    return rows


def note(test_run: dict[str, Any] | None) -> str | None:
    """Why the type check and the lint did not run on the merged tree, when known."""
    return (test_run or {}).get("static_reason")


__all__ = [
    "NO_CHANGED_FILES",
    "note",
    "static_failed",
    "status",
    "suite_failed",
    "summary",
]
