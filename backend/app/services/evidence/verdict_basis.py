"""What each check rests on, and the verdict that follows.

A check passes in two very different ways: because the platform observed
something (a file the daemon read back, a test run's exit status, a CI
conclusion), or because there was nothing to check ("no file paths claimed").
Until issue #957 the verdict did not tell them apart, so a run nobody had
observed could come back ``verified``. POSITIONING rule 3 asks for
``unverifiable`` there.

Three classes, by check name:

- ``OBSERVATIONS``: the outcome is an observation of the work by the daemon,
  a CI run or the backend. A check that can also pass with nothing to look at
  counts only when its guard finds what it looked at in the evidence, and
  never when it records that it had nothing to compare (policy ``v7``).
- ``CONTEXT``: read from the evidence, but a record, a classification or a
  comparison that says nothing about whether the work holds (the tool calls
  made, the package names a registry knows, tests removed).
- Anything else reads what the producer sent (its artifact, its claims) or is
  the tier. The backend parsing an artifact proves what the artifact says, not
  that the work was done. A name in neither set is read this way, so a new
  check earns nothing until someone classifies it.

``settle`` marks each check (``basis``: ``observation``, or ``supplied`` when
the evidence is a caller's), and returns the verdict: a refutation wins, then
``unverifiable``, and ``verified`` needs at least one observation the platform
made. When only that is missing, the check ``observed_by_platform`` is added
with the reason, so a person reads why.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from services.contracts import verdict_gaps
from services.contracts.verdicts import (
    VERDICT_REFUTED,
    VERDICT_UNVERIFIABLE,
    VERDICT_VERIFIED,
)
from services.evidence import (
    app_check,
    changelog_diff,
    ci_conclusion,
    command_runs,
    company_standards_check,
    criteria_tests,
    doc_build,
    doc_links,
    doc_snippets,
    evidence_origin,
    file_shrink,
    metric_matches,
    out_of_scope,
    planted_faults,
    secops_checks,
    security_probe,
    test_counts,
    test_harness,
    tests_removed,
    wstg_tests,
)

CHECK_NAME = "observed_by_platform"
OBSERVATION = "observation"
SUPPLIED = "supplied"
# Why nothing counted, by name (the UI words them).
NOTHING_OBSERVED = "nothing_observed"
SUPPLIED_EVIDENCE = "supplied_evidence"


# How the workspace names itself in the ``ci`` it restates a test run as.
WORKSPACE_DAEMON = ci_conclusion.WORKSPACE_DAEMON
_ON_DISK = ("written", "deleted", "deleted_folder")


def _daemon_wrote(evidence: dict[str, Any]) -> bool:
    writes = evidence.get("workspace_writes")
    return isinstance(writes, list) and any(
        isinstance(w, dict) and w.get("status") in _ON_DISK for w in writes
    )


def _tests_ran(evidence: dict[str, Any]) -> bool:
    """Whether the run shows that a test ran: one passed, or it did not exit 0
    (its failures were read). An exit 0 with no count shows only an exit 0."""
    return test_counts.shows_tests(evidence.get("test_run"))


def _commands_ran(evidence: dict[str, Any]) -> bool:
    """Whether a required command shows something: a suite as ``_tests_ran``,
    any other command by its exit status."""
    return any(
        r.get("kind") != "suite" or test_counts.shows_tests(r)
        for r in evidence.get("command_runs") or []
        if isinstance(r, dict)
    )


def _ci_concluded(evidence: dict[str, Any]) -> bool:
    ci = evidence.get("ci")
    if isinstance(ci, dict) and ci.get("source") == WORKSPACE_DAEMON:
        # The delivery's own test run restated: worth what that run shows.
        return _tests_ran(evidence)
    return isinstance(ci, dict) and ci.get("conclusion") in (
        "success",
        "failure",
        "timed_out",
    )


OBSERVATIONS: dict[str, Callable[[dict[str, Any]], bool] | None] = {
    "files_written": _daemon_wrote,
    "claimed_tests_evidenced": _ci_concluded,
    ci_conclusion.CHECK_NAME: None,
    "tests_run": _tests_ran,
    "console_run": None,
    command_runs.CHECK_NAME: _commands_ran,
    app_check.CHECK_INSTALL: None,
    app_check.CHECK_APP: None,
    app_check.CHECK_E2E: None,
    security_probe.CHECK_NAME: None,
    criteria_tests.CHECK_CRITERIA: None,
    doc_build.CHECK_NAME: None,
    changelog_diff.CHECK_NAME: None,
    metric_matches.CHECK_MATCHES: None,
    metric_matches.CHECK_THRESHOLD: None,
    secops_checks.CHECK_NAME: None,
}

CONTEXT = frozenset(
    {
        "tools_used",
        "context_read",
        "sources",
        "sandbox",
        "grounded",
        doc_snippets.CHECK_NAME,
        criteria_tests.CHECK_UNTOUCHED,
        wstg_tests.CHECK_NAME,
        doc_links.CHECK_LINKS,
        doc_links.CHECK_CODE_PATHS,
        company_standards_check.CHECK_NAME,
        tests_removed.CHECK_NAME,
        test_harness.CHECK_NAME,
        planted_faults.CHECK_NAME,
        file_shrink.CHECK_NAME,
        out_of_scope.CHECK_NAME,
    }
)


def _concluded(check: dict[str, Any]) -> bool:
    return check.get("outcome") in ("pass", VERDICT_REFUTED)


def observes(check: dict[str, Any], evidence: dict[str, Any] | None) -> bool:
    """Whether *check*'s outcome is an observation of the work in *evidence*."""
    name = check.get("name")
    if name not in OBSERVATIONS or not _concluded(check):
        return False
    guard = OBSERVATIONS[name]
    return (
        guard is None
        or check.get("outcome") == VERDICT_REFUTED
        or guard(evidence or {})
    )


def aggregate_verdict(checks: list[dict]) -> str:
    """The verdict the outcomes alone give, whatever they rest on."""
    outcomes = {check["outcome"] for check in checks}
    if VERDICT_REFUTED in outcomes:
        return VERDICT_REFUTED
    if VERDICT_UNVERIFIABLE in outcomes:
        return VERDICT_UNVERIFIABLE
    return VERDICT_VERIFIED


def _mark(
    checks: list[dict], evidence: dict[str, Any] | None, origin: dict[str, Any]
) -> None:
    platform = evidence_origin.is_platform(origin)
    for check in checks:
        observed = observes(check, evidence)
        if platform:
            # A check with nothing to compare shows nothing, whatever the
            # evidence holds beside it.
            if observed and not verdict_gaps.had_nothing(check):
                check["basis"] = OBSERVATION
        elif evidence and (
            observed or (check.get("name") in CONTEXT and _concluded(check))
        ):
            check["basis"] = SUPPLIED
            check["observation"] = (
                f"by the evidence {evidence_origin.who(origin)} supplied: "
                f"{check.get('observation') or ''}"
            )


def _missing(checks: list[dict], origin: dict[str, Any]) -> dict[str, Any]:
    if any(check.get("basis") == SUPPLIED for check in checks):
        cause = SUPPLIED_EVIDENCE
        text = (
            f"the evidence was supplied by {evidence_origin.who(origin)}, not "
            "observed by the platform: it can refute this run, not verify it"
        )
    else:
        cause = NOTHING_OBSERVED
        text = (
            "the platform observed nothing of this run (no claimed file written, no test "
            "or command run, no CI conclusion): its artifact and claims are the "
            "producer's own account"
        )
    return {
        "name": CHECK_NAME,
        "outcome": VERDICT_UNVERIFIABLE,
        "cause": cause,
        "observation": text,
    }


def settle(
    checks: list[dict], evidence: dict[str, Any] | None, origin: dict[str, Any]
) -> str:
    """The run's verdict over *checks*, each marked with what it rests on; adds
    ``observed_by_platform`` when that is all that keeps it from ``verified``.
    Each check that may have had nothing to compare says whether it did
    (``contracts/verdict_gaps``), which changes no outcome."""
    verdict_gaps.record_emptiness(checks)
    _mark(checks, evidence, origin)
    verdict = aggregate_verdict(checks)
    if verdict != VERDICT_VERIFIED or any(
        check.get("basis") == OBSERVATION for check in checks
    ):
        return verdict
    checks.append(_missing(checks, origin))
    return VERDICT_UNVERIFIABLE
