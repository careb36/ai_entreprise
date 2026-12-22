"""What a verdict did not check, as stable codes.

A verdict says how the checks came out. It does not say which checks had
nothing to look at, whether a test ran, or where the code ran, so
``verified`` could be read as more than it is. ``of`` lists that beside the
verdict, computed from the recorded checks alone: the same record always gives
the same list, and a record from before a field existed is said not to hold
it, never read as if it had been checked. After the verdict of
anthropics/rattle (Apache-2.0), which lists what a proof rests on; no code is
copied.

It decides nothing: no outcome and no verdict reads it.

Each entry is ``{"code", "checks"}``: the code, and the names of the checks it
speaks for (a check is named by one entry). ``criteria_unmeasured`` also has
``items``, the criteria's ids. The codes are an interface (the page words them
under ``evidence.gap``): add one, never rename one.

``nothing_to_check`` is the field a check in ``MAY_HAVE_NOTHING`` records:
``True`` when there was nothing to compare, ``False`` when there was. Without
it the record is older and does not say (``emptiness_not_recorded``).

Pure: plain data in, plain data out.
"""

from __future__ import annotations

from typing import Any

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE

NOTHING_TO_CHECK = "nothing_to_check"
# The checks that compare one thing with another and pass when there is
# neither. A record (the tool calls, what was read) is not one of them.
MAY_HAVE_NOTHING = frozenset(
    {
        "artifact_nonempty",
        "claimed_files_present",
        "claimed_tests_evidenced",
        "files_written",
        "protected_paths",
        "docs_links",
        "docs_code_paths",
        "company_standards",
    }
)
_CLAIM_CHECKS = ("claimed_files_present", "claimed_tests_evidenced")
# The checks whose outcome means that the delivery's code ran.
_RUNS_CODE = (
    "tests_run",
    "required_commands",
    "dependencies_installed",
    "application_started",
    "e2e_run",
)

NO_CHECKS_RECORDED = "no_checks_recorded"
VERIFIER_ERROR = "verifier_error"
NOTHING_OBSERVED = "nothing_observed"
SUPPLIED_EVIDENCE = "supplied_evidence"
NO_TESTS_RUN = "no_tests_run"
NO_TEST_PASSED = "no_test_passed"
TESTS_UNCOUNTED = "tests_uncounted"
CRITERIA_UNMEASURED = "criteria_unmeasured"
RAN_UNISOLATED = "ran_unisolated"
ISOLATION_UNKNOWN = "isolation_unknown"
UNVERIFIABLE_CHECKS = "unverifiable_checks"
NOTHING_CLAIMED = "nothing_claimed"
NOTHING_TO_CHECK_FOR = "nothing_to_check_for"
FAULTS_NOT_PLANTED = "faults_not_planted"
EMPTINESS_NOT_RECORDED = "emptiness_not_recorded"
# In the order ``of`` gives them: what weighs most on the verdict first.
CODES = (
    NO_CHECKS_RECORDED,
    VERIFIER_ERROR,
    NOTHING_OBSERVED,
    SUPPLIED_EVIDENCE,
    NO_TESTS_RUN,
    NO_TEST_PASSED,
    TESTS_UNCOUNTED,
    CRITERIA_UNMEASURED,
    RAN_UNISOLATED,
    ISOLATION_UNKNOWN,
    UNVERIFIABLE_CHECKS,
    NOTHING_CLAIMED,
    NOTHING_TO_CHECK_FOR,
    FAULTS_NOT_PLANTED,
    EMPTINESS_NOT_RECORDED,
)

Check = dict[str, Any]


def nothing(name: str, observation: str) -> Check:
    """The check *name* when there was nothing for it to compare."""
    return {
        "name": name,
        "outcome": "pass",
        NOTHING_TO_CHECK: True,
        "observation": observation,
    }


def record_emptiness(checks: list[Check]) -> None:
    """Make every check that may have had nothing to check say whether it did."""
    for check in checks:
        if check.get("name") in MAY_HAVE_NOTHING:
            check.setdefault(NOTHING_TO_CHECK, False)


def had_nothing(check: Check) -> bool:
    """Whether *check* passed because there was nothing to compare, as recorded."""
    return check.get("outcome") == "pass" and check.get(NOTHING_TO_CHECK) is True


def _unsaid(check: Check) -> bool:
    """Whether *check* passed and its record, an older one, does not say if it
    had anything to compare. Its ``basis`` does not settle it: that says what
    the evidence held, not that there was a claim to hold against it."""
    return (
        check.get("name") in MAY_HAVE_NOTHING
        and check.get("outcome") == "pass"
        and NOTHING_TO_CHECK not in check
    )


def outcome_word(check: Check) -> str:
    """*check*'s outcome for a text that lists outcomes: an empty pass is
    named, never listed as a pass."""
    return "nothing to check" if had_nothing(check) else str(check.get("outcome") or "")


def _concluded(check: Check | None) -> bool:
    return (check or {}).get("outcome") in ("pass", VERDICT_REFUTED)


def _tests(by: dict[str, Check]) -> tuple[str, list[str]] | None:
    """What is missing of the tests, and the checks that say it."""
    run = by.get("tests_run")
    if run is None:
        commands = by.get("required_commands") or {}
        suites = {
            r.get("outcome")
            for r in commands.get("runs") or []
            if isinstance(r, dict) and r.get("kind") == "suite"
        }
        if VERDICT_REFUTED in suites:
            return None
        if "pass" in suites:  # The run's record there holds no count.
            return TESTS_UNCOUNTED, []
        claimed = by.get("claimed_tests_evidenced") or {}
        # A CI conclusion held against a claim stands for the platform's own run.
        if claimed.get("basis") == "observation" and not had_nothing(claimed):
            return None
        return NO_TESTS_RUN, []
    if run.get("outcome") == VERDICT_REFUTED:
        return None
    if run.get("outcome") != "pass":
        skipped = run.get("cause") == NO_TEST_PASSED
        return NO_TEST_PASSED if skipped else NO_TESTS_RUN, ["tests_run"]
    counts = run.get("counts")
    passed = counts.get("passed") if isinstance(counts, dict) else None
    if passed is None:
        return TESTS_UNCOUNTED, ["tests_run"]
    return None if passed else (NO_TEST_PASSED, ["tests_run"])


def _unmeasured(check: Check | None) -> list[str]:
    """The criteria of the task no test spoke for."""
    if not check:
        return []
    results = check.get("results")
    missing = [
        str(criterion)
        for criterion, result in (results if isinstance(results, dict) else {}).items()
        if result == "missing"
    ]
    return missing + [str(c) for c in check.get("untested") or []]


def _isolation(by: dict[str, Check]) -> tuple[str, list[str]] | None:
    """Whether the delivery's code ran unisolated, or the record does not say."""
    ran = [name for name in _RUNS_CODE if _concluded(by.get(name))]
    applied = (by.get("application_started") or {}).get("sandbox")
    app = applied if isinstance(applied, dict) and "application_started" in ran else {}
    seen = {
        "sandbox": (by.get("sandbox") or {}).get("isolated"),
        "application_started": False
        if app.get("mode") == "host"
        else app.get("isolated"),
    }
    if outside := [name for name, isolated in seen.items() if isolated is False]:
        return RAN_UNISOLATED, outside
    if (ran or "sandbox" in by) and True not in seen.values():
        return ISOLATION_UNKNOWN, ["sandbox"] if "sandbox" in by else []
    return None


def of(checks: list[Any] | None) -> list[dict[str, Any]]:
    """What the verdict over *checks* did not check, most weighty first."""
    rows = [c for c in checks or [] if isinstance(c, dict)]
    if not rows:
        return [{"code": NO_CHECKS_RECORDED, "checks": []}]
    if failed := [r["name"] for r in rows if r.get("cause") == VERIFIER_ERROR]:
        return [{"code": VERIFIER_ERROR, "checks": failed}]
    by = {str(r.get("name")): r for r in rows}
    gaps: list[dict[str, Any]] = []
    named: set[str] = set()

    def add(code: str, names: list[str], **extra: Any) -> None:
        gaps.append({"code": code, "checks": names, **extra})
        named.update(names)

    unobserved = by.get("observed_by_platform") or {}
    supplied = any(r.get("basis") == "supplied" for r in rows)
    if unobserved.get("cause") == NOTHING_OBSERVED:
        add(NOTHING_OBSERVED, ["observed_by_platform"])  # It says no test ran too.
    else:
        if supplied:
            add(SUPPLIED_EVIDENCE, ["observed_by_platform"] if unobserved else [])
        if found := _tests(by):
            add(*found)
    criteria = by.get("criteria_tests")
    if unmeasured := _unmeasured(criteria):
        add(CRITERIA_UNMEASURED, ["criteria_tests"], items=unmeasured)
    if found := _isolation(by):
        add(*found)
    # By name, once: two scans share one name.
    if left := list(
        dict.fromkeys(
            str(r.get("name"))
            for r in rows
            if r.get("outcome") == VERDICT_UNVERIFIABLE and r.get("name") not in named
        )
    ):
        add(UNVERIFIABLE_CHECKS, left)

    empty = [str(r.get("name")) for r in rows if had_nothing(r)]
    written = by.get("files_written")
    if (
        all(name in empty for name in _CLAIM_CHECKS)
        and (written is None or had_nothing(written))
        and "metric_matches" not in by
    ):
        about = (*_CLAIM_CHECKS, "files_written", "artifact_nonempty")
        add(NOTHING_CLAIMED, [name for name in empty if name in about])
    if rest := [name for name in empty if name not in named]:
        add(NOTHING_TO_CHECK_FOR, rest)

    tests = by.get("tests_run") or {}
    passed = tests.get("outcome") == "pass" and (tests.get("counts") or {}).get(
        "passed"
    )
    faults = by.get("planted_faults") or {}
    if passed and not faults.get("planted"):
        add(FAULTS_NOT_PLANTED, ["planted_faults"] if faults else [])

    if unsaid := [str(r.get("name")) for r in rows if _unsaid(r)]:
        add(EMPTINESS_NOT_RECORDED, unsaid)
    return gaps


def rests_on(checks: list[Any] | None) -> list[str]:
    """The checks whose outcome is the platform's own observation of the work,
    without the ones that had nothing to compare or do not say."""
    return list(
        dict.fromkeys(
            str(c.get("name"))
            for c in checks or []
            if isinstance(c, dict)
            and c.get("basis") == "observation"
            and not (had_nothing(c) or _unsaid(c))
        )
    )


__all__ = [
    "CODES",
    "MAY_HAVE_NOTHING",
    "NOTHING_TO_CHECK",
    "had_nothing",
    "nothing",
    "of",
    "outcome_word",
    "record_emptiness",
    "rests_on",
]
