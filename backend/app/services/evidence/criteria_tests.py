"""The acceptance tests per criterion, as the daemon's test run saw them.

The runner's per-test lines (pytest ``-v``, jest, vitest, go, cargo) are
read back into criterion ids: a test whose name carries ``req_1_2`` speaks
for ``REQ-1.2``. What comes out is an observation, from the daemon's output,
never from the agent. The Verifier's checks live here too:
``criteria_tests`` (what the run said of the task's criteria) and
``acceptance_tests_untouched`` (an implementation task left the test files
alone). ``services.evidence.acceptance`` plans the test-writing tasks and reads the
database; this module reads only text and evidence dicts.
"""

from __future__ import annotations

import re
from typing import Any

from services.evidence import test_counts

ACCEPTANCE_KIND = "acceptance_tests"
CHECK_CRITERIA = "criteria_tests"
CHECK_UNTOUCHED = "acceptance_tests_untouched"
RESULT_PASS, RESULT_FAIL, RESULT_MISSING = "pass", "fail", "missing"
HOLD_AREA = "acceptance tests"

# Per-test lines of the runners the daemon may run: the test's name and
# whether it passed. Playwright's list reporter (``✓  1 [project] ›
# e2e/req_1_2.spec.ts:3:5 › REQ-1.2 title (1.2s)``, ``✘``; ``ok`` and ``x``
# where the terminal has no UTF-8), pytest ``-v`` (``path::name PASSED``),
# its short summary (``FAILED path::name - …``), pytest-xdist's ``-v``
# (``[gw5] [ 45%] PASSED path::name``), jest and vitest (``✓ name``
# / ``✕ name``, ``×``), go (``--- PASS: Name``), cargo (``test name ...
# ok``), mocha (``✓``/``N)``).
_LINE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"^\s*(✓|✔|✘|ok|x)\s+\d+\s+(.*\S:\d+:\d+\s+›\s+.+?)"
            r"(?:\s+\(\d+(?:\.\d+)?\s*m?s\))?\s*$"
        ),
        "playwright",
    ),
    (re.compile(r"^\s*(\S+::\S+)\s+(PASSED|FAILED|ERROR|XPASS|XFAIL)\b"), "pytest"),
    # pytest-xdist's verbose line (``[gw5] [ 45%] PASSED path::name``), as
    # the backend's suite prints it since it runs in parallel by default
    # (#592), reads the same way as the short summary.
    (
        re.compile(
            r"^\s*(?:\[gw\d+\]\s+\[\s*\d+%\]\s+)?(PASSED|FAILED|ERROR|XPASS|XFAIL)"
            r"\s+(\S+::\S+)"
        ),
        "pytest-summary",
    ),
    (re.compile(r"^\s*[✓✔]\s+(.+?)(?:\s+\(\d+\s*m?s\))?\s*$"), "tick"),
    (re.compile(r"^\s*[✕✗×]\s+(.+?)(?:\s+\(\d+\s*m?s\))?\s*$"), "cross"),
    (re.compile(r"^\s*---\s+(PASS|FAIL):\s+(\S+)"), "go"),
    (re.compile(r"^\s*test\s+(\S+)\s+\.\.\.\s+(ok|FAILED)\b"), "cargo"),
)
_PASS_WORDS = {"PASSED", "XPASS", "PASS", "ok"}


# What a test file's name looks like, in the runners the daemon may run:
# ``test_*.py``, ``*_test.py``/``*_test.go``, ``*.test.ts``, ``*.spec.ts``,
# ``FooTest.java``, ``foo_spec.rb``. A manifest or a configuration file QA
# delivered beside its tests (``package.json``, ``playwright.config.ts``) is
# not one, and is never guarded as an acceptance test.
_TEST_FILE = re.compile(
    r"^(?:test_.+|.+_test|.+\.(?:test|spec))\.[A-Za-z0-9]+$"
    r"|^.+Tests?\.(?:java|kt|cs)$|^.+_spec\.rb$"
)


def is_test_file(path: Any) -> bool:
    """Whether *path* names a test file (by its name, never its folder)."""
    if not isinstance(path, str):
        return False
    return bool(_TEST_FILE.match(path.replace("\\", "/").rsplit("/", 1)[-1]))


def token(criterion_id: str) -> str:
    """The test-name token of a criterion id: ``REQ-1.2`` → ``req_1_2``."""
    return re.sub(r"[^a-z0-9]+", "_", str(criterion_id).lower()).strip("_")


def _normalized(name: str) -> str:
    # camelCase split first (``TestReq_1_1`` → ``test_req_1_1``), then lowered.
    return re.sub(
        r"[^a-z0-9]+", "_", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()
    )


def names_criterion(test_name: str, criterion_id: str) -> bool:
    """Whether a test's name carries the criterion's token as a whole word."""
    return (
        re.search(
            rf"(?<![a-z0-9]){re.escape(token(criterion_id))}(?![0-9])",
            _normalized(test_name),
        )
        is not None
    )


def _playwright_name(text: str) -> str:
    """A Playwright test's title (``[project] › file:line:col › title``); its
    file when the title carries no number, so ``e2e/req_1_2.spec.ts`` still
    names the criterion. Never both: a file holding another criterion's test
    must not speak for it."""
    parts = [p.strip() for p in text.split(" › ")]
    at = next(
        (i for i, p in enumerate(parts) if re.search(r":\d+:\d+$", p)), len(parts) - 1
    )
    title = " › ".join(parts[at + 1 :])
    return title if re.search(r"\d", title) else parts[at].rsplit(":", 2)[0]


def test_lines(output: str) -> list[tuple[str, bool]]:
    """The per-test lines of a runner's output: ``(test name, passed)``."""
    found: list[tuple[str, bool]] = []
    for raw in (output or "").splitlines():
        line = re.sub(r"\x1b\[[0-9;]*m", "", raw)
        for pattern, kind in _LINE_PATTERNS:
            match = pattern.match(line)
            if not match:
                continue
            if kind == "playwright":
                found.append(
                    (
                        _playwright_name(match.group(2)),
                        match.group(1) in ("✓", "✔", "ok"),
                    )
                )
            elif kind == "pytest":
                found.append((match.group(1), match.group(2) in _PASS_WORDS))
            elif kind == "pytest-summary":
                found.append((match.group(2), match.group(1) in _PASS_WORDS))
            elif kind == "tick":
                found.append((match.group(1), True))
            elif kind == "cross":
                found.append((match.group(1), False))
            elif kind == "go":
                found.append((match.group(2), match.group(1) in _PASS_WORDS))
            elif kind == "cargo":
                found.append((match.group(1), match.group(2) in _PASS_WORDS))
            break
    return found


def results_from_output(output: str, criterion_ids: list[str]) -> dict[str, str]:
    """Per criterion, ``pass``, ``fail`` or ``missing``, from the runner's output.

    A criterion with several tests passes only when every one of them did;
    one named by no test line is ``missing``.
    """
    lines = test_lines(output)
    results: dict[str, str] = {}
    for cid in criterion_ids:
        outcomes = [passed for name, passed in lines if names_criterion(name, cid)]
        if not outcomes:
            results[cid] = RESULT_MISSING
        else:
            results[cid] = RESULT_PASS if all(outcomes) else RESULT_FAIL
    return results


def failing_tests(output: str) -> list[str]:
    """The names of the tests that failed, from the runner's per-test lines."""
    return list(
        dict.fromkeys(name for name, passed in test_lines(output) if not passed)
    )


# How many failing tests a record keeps by name.
FAILURES_KEPT = 50
# How many failing tests a refuted run's observation quotes. A suite that broke
# broadly still says how many it left out, but the first names come first.
FAILING_TESTS_QUOTED = 20
# How many of them are quoted with the reason their summary line gives.
REASONS_QUOTED = 10


def failure_summary(test_run: dict[str, Any]) -> str:
    """What a failed run's observation leads with: the failing tests the
    daemon's output named (bounded, with how many more), the criteria they
    speak for, and the end of the output last. ``""`` when the output named
    no test, so the caller falls back to the tail alone."""
    names = [
        name
        for name in test_run.get("failing_tests") or []
        if isinstance(name, str) and name
    ]
    if not names:
        return ""
    shown = names[:FAILING_TESTS_QUOTED]
    count = test_run.get("failing_count")
    total = (
        count if isinstance(count, int) and not isinstance(count, bool) else len(names)
    )
    more = max(total - len(shown), 0)
    reasons = test_run.get("failure_reasons")
    reasons = reasons if isinstance(reasons, dict) else {}
    quoted = [
        f"{name} ({reasons[name]})"
        if i < REASONS_QUOTED and reasons.get(name)
        else name
        for i, name in enumerate(shown)
    ]
    parts = ["failing tests: " + ", ".join(quoted)]
    if more:
        parts[0] += f" (and {more} more)"
    logged = [m for m in test_run.get("logged_errors") or [] if isinstance(m, str)]
    if logged:
        parts.append("the tests logged: " + " | ".join(logged))
    criteria = test_run.get("criteria")
    if isinstance(criteria, dict) and criteria:
        results = ", ".join(
            f"{criterion} {result}" for criterion, result in criteria.items()
        )
        parts.append(f"criteria: {results}")
    tail = (test_run.get("output_tail") or "").strip()[-400:]
    if tail:
        parts.append(f"output ends: {tail}")
    return "; ".join(parts)


def verbose_command(command: str) -> str:
    """The test command with per-test output where the runner is known.

    pytest prints one line per test with ``-v``; ``-q`` would hide them.
    Other runners are left as configured (``DELIVERY_TEST_COMMAND`` can name
    a verbose one: ``jest --verbose``, ``vitest --reporter=verbose``).
    """
    if "pytest" in command:
        stripped = re.sub(
            r"\s+", " ", re.sub(r"(?<=\s)-q(?=\s|$)", "", command)
        ).strip()
        return (
            stripped if re.search(r"(?<=\s)-v+(?=\s|$)", stripped) else f"{stripped} -v"
        )
    if "go test" in command and "-v" not in command.split():
        # -v must precede the package pattern.
        return (
            command.replace("go test ", "go test -v ", 1)
            if "go test " in command
            else "go test -v"
        )
    return command


# pytest's short summary: ``FAILED tests/x.py::test_y - ModuleNotFoundError: …``.
_SUMMARY_LINE = re.compile(r"^(?:FAILED|ERROR) (\S+::\S+) - (.+)$", re.MULTILINE)


def failure_reasons(output: str) -> dict[str, str]:
    """Per failing test, the reason the runner's summary line gives (cut to
    200 characters, at most 50 tests); ``{}`` when the output has none."""
    reasons: dict[str, str] = {}
    for name, reason in _SUMMARY_LINE.findall(output or ""):
        if name not in reasons and len(reasons) < 50:
            reasons[name] = reason.strip()[:200]
    return reasons


# pytest's captured log: ``WARNING  logger:record.py:161 AgentRun recording
# failed for item=1: external_ref``. An error the code under test caught and
# logged is often the cause the assertion lines only show as a symptom.
_LOGGED_LINE = re.compile(
    r"^(ERROR|CRITICAL|WARNING)\s+[\w.\-]+:[\w./\-]+\.py:\d+\s+(.+)$",
    re.MULTILINE,
)
_FAILURE_WORDS = re.compile(r"fail|error|exception|traceback", re.IGNORECASE)
LOGGED_QUOTED = 5


def logged_errors(output: str) -> list[str]:
    """The distinct errors the tests' captured logs show (``ERROR`` and
    ``CRITICAL`` lines, and ``WARNING`` lines that report a failure), at most
    ``LOGGED_QUOTED``, each cut to 200 characters, in the order seen."""
    found: list[str] = []
    for level, message in _LOGGED_LINE.findall(output or ""):
        if level == "WARNING" and not _FAILURE_WORDS.search(message):
            continue
        message = message.strip()[:200]
        if message not in found:
            found.append(message)
        if len(found) >= LOGGED_QUOTED:
            break
    return found


def record_results(evidence: dict[str, Any], output: str) -> None:
    """Add to ``evidence["test_run"]`` what the runner's output says per
    criterion (``criteria``), which tests failed (``failing_tests``, at most
    50), how many did (``failing_count``, uncapped) and why, per its summary
    line (``failure_reasons``), and how many passed (``counts``,
    ``test_counts.record``).

    The failing tests and their reasons are kept for every run, not only an
    acceptance task's: they are what a send-back leads with
    (``failure_summary``). In sprint 6 (issue #782) a ``pytest -q`` run's
    observation was its last 400 characters, the middle of an assertion's
    list, while its summary line said exactly what to run."""
    test_run = evidence.get("test_run")
    if not isinstance(test_run, dict):
        return
    record_failures(test_run, output)
    test_counts.record(evidence, output)
    test_run["failure_reasons"] = failure_reasons(output)
    test_run["logged_errors"] = logged_errors(output)
    acceptance = evidence.get("acceptance")
    if acceptance:
        test_run["criteria"] = results_from_output(output, acceptance.get("all") or [])


def record_failures(run: dict[str, Any], output: str) -> None:
    """The tests that failed on a recorded *run* (a test run or a folder's
    suite): at most ``FAILURES_KEPT`` names, and how many there were."""
    names = failing_tests(output)
    run["failing_tests"] = names[:FAILURES_KEPT]
    run["failing_count"] = len(names)


def complete_failures(run: dict[str, Any] | None) -> list[str]:
    """The run's failing tests when the list is known to hold every one of
    them, else ``[]``: a failure nobody can name cannot be excused. The list
    is not whole when ``failing_count`` says otherwise, when a record without
    that count is as long as the cut, or when the runner's own summary counts
    more failures than the output named."""
    run = run or {}
    names = [n for n in run.get("failing_tests") or [] if isinstance(n, str) and n]
    count = run.get("failing_count")
    if count is None:
        if len(names) >= FAILURES_KEPT:
            return []
    elif isinstance(count, bool) or count != len(names):
        return []
    counts = run.get("counts")
    stated = counts.get("failed") if isinstance(counts, dict) else None
    if isinstance(stated, int) and stated > len(names):
        return []
    return names


def excused_failures(evidence: dict[str, Any]) -> tuple[bool, list[str]]:
    """Whether every failing test is an acceptance test of an excused criterion,
    and those criteria. A run whose failures could not be read, or whose list
    of them is not whole (``complete_failures``), excuses none."""
    return excused_among(
        complete_failures(evidence.get("test_run")), evidence.get("acceptance") or {}
    )


def excused_among(
    failing: list[str], acceptance: dict[str, Any]
) -> tuple[bool, list[str]]:
    """``excused_failures`` over any list of failing test names (a unit run's
    or a browser run's)."""
    if not failing:
        return False, []
    excused: list[str] = []
    for name in failing:
        cid = next(
            (c for c in acceptance.get("excused") or [] if names_criterion(name, c)),
            None,
        )
        if cid is None:
            return False, []
        if cid not in excused:
            excused.append(cid)
    return True, excused


def _combined(unit: str | None, browser: str | None) -> str:
    """One criterion's result over its unit and browser tests: a failure in
    either fails it; otherwise a pass in either passes it."""
    if RESULT_FAIL in (unit, browser):
        return RESULT_FAIL
    if RESULT_PASS in (unit, browser):
        return RESULT_PASS
    return RESULT_MISSING


# Source files, by extension: configuration and data do not implement a criterion.
_SOURCE = re.compile(
    r"\.(?:py|[cm]?[jt]sx?|vue|svelte|go|rs|java|kts?|cs|fs|php|rb|c|cc|cpp|h|hpp"
    r"|swift|scala|ex|exs|dart|lua|r|jl|sh|sql|html?)$",
    re.IGNORECASE,
)
_NOT_SOURCE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|e2e)/|(?:^|/)(?:conftest|setup|noxfile)\.py$"
    r"|\.config\.[cm]?[jt]s$"
)


def _has_source(evidence: dict[str, Any]) -> bool | None:
    """Whether the project holds code beside its tests, by the daemon's
    listing after the delivery; ``None`` when the listing is missing or cut."""
    listing = evidence.get("project_files")
    if not isinstance(listing, dict) or not isinstance(listing.get("files"), list):
        return None
    files = listing["files"]
    if any(
        _SOURCE.search(f) and not _NOT_SOURCE.search(f) and not is_test_file(f)
        for f in files
        if isinstance(f, str)
    ):
        return True
    return None if listing.get("truncated") else False


def _passed_first(evidence: dict[str, Any], own: dict[str, str]) -> dict[str, Any]:
    """What to add to the check of a test-writing task whose tests already
    pass for criteria nobody has implemented (``acceptance["excused"]``).

    An acceptance test shows something only if it fails while the behaviour is
    absent (test-driven development's red step; Rattle's skill asks the same
    of a contract: break the body and see the build refuse it). With no
    source file in the project there is nothing to pass, so the check is
    refuted and QA writes the test again, once: a criterion that still passes
    after QA was told (``acceptance["told"]``) may be one an absent program
    meets, and a person decides. With code already there the
    behaviour may exist: when every test of the task passes, a person decides
    (``held``); when only some do, they are named and nothing waits."""
    excused = set((evidence.get("acceptance") or {}).get("excused") or [])
    early = [c for c, r in own.items() if r == RESULT_PASS and c in excused]
    if not early:
        return {}
    names = ", ".join(early)
    told = set((evidence.get("acceptance") or {}).get("told") or [])
    no_code = _has_source(evidence) is False
    if no_code and not told.issuperset(early):
        return {
            "outcome": "refuted",
            "passed_first": early,
            "observation": (
                f"the test passes for {names} although the project has no code yet: "
                "it does not check the criterion. Import the code under test inside "
                "the test, call it, and assert the criterion's `then`"
            ),
        }
    if no_code:
        return {
            "passed_first": early,
            "held": True,
            "observation": (
                f"the test still passes for {names} with no code in the project, "
                "after it was written again: a person decides whether it checks them"
            ),
        }
    held = len(early) == len(own)
    return {
        "passed_first": early,
        "held": held,
        "observation": (
            f"the test already passes for {names}, not implemented by any task yet: "
            "either the project did this before or the test does not check it"
            + ("; a person decides" if held else "")
        ),
    }


def hold_reason(result: dict[str, Any] | None) -> str | None:
    """The reason the ``risk_tier`` check rises to ``high``, or ``None``."""
    if not result or not result.get("held"):
        return None
    return str(result["observation"])


def check_criteria(evidence: dict[str, Any]) -> dict[str, Any] | None:
    """The ``criteria_tests`` check: per covered criterion with a test task,
    what the observed run said, with the covered criteria that have no test
    task as ``untested``. ``None`` when none has one."""
    check = _judge_criteria(evidence)
    acceptance = evidence.get("acceptance") or {}
    tested = acceptance.get("tested") or []
    untested = [c for c in acceptance.get("covers") or [] if c not in tested]
    return {**check, "untested": untested} if check and untested else check


def _judge_criteria(evidence: dict[str, Any]) -> dict[str, Any] | None:
    acceptance = evidence.get("acceptance") or {}
    tested = acceptance.get("tested") or []
    if not tested:
        return None
    results = (evidence.get("test_run") or {}).get("criteria")
    if not isinstance(results, dict):
        reason = (evidence.get("test_run") or {}).get(
            "reason"
        ) or "the tests were not run"
        return {
            "name": CHECK_CRITERIA,
            "outcome": "unverifiable",
            "observation": f"{', '.join(tested)}: {reason}",
            "results": {c: RESULT_MISSING for c in tested},
        }
    # A browser smoke test of the criterion (``services/browser_smoke.py``),
    # read from the e2e run's output: a failure there fails the criterion.
    browser = ((evidence.get("app_run") or {}).get("e2e") or {}).get("criteria") or {}
    own = {c: _combined(results.get(c), browser.get(c)) for c in tested}
    words = ", ".join(f"{c} {r}" for c, r in own.items())
    if acceptance.get("kind") == ACCEPTANCE_KIND:
        missing = [c for c, r in own.items() if r == RESULT_MISSING]
        if missing:
            return {
                "name": CHECK_CRITERIA,
                "outcome": "refuted",
                "observation": (
                    f"no test ran for {', '.join(missing)} (name one test_{token(missing[0])}_…"
                    " and import the code under test inside it)"
                ),
                "results": own,
            }
        return {
            "name": CHECK_CRITERIA,
            "outcome": "pass",
            "observation": f"a test ran for every criterion: {words}",
            "results": own,
            **_passed_first(evidence, own),
        }
    if any(r == RESULT_FAIL for r in own.values()):
        return {
            "name": CHECK_CRITERIA,
            "outcome": "refuted",
            "observation": words,
            "results": own,
        }
    if any(r == RESULT_MISSING for r in own.values()):
        return {
            "name": CHECK_CRITERIA,
            "outcome": "unverifiable",
            "observation": words + " (no test named for it ran)",
            "results": own,
        }
    return {
        "name": CHECK_CRITERIA,
        "outcome": "pass",
        "observation": words,
        "results": own,
    }


def check_untouched(
    claimed: list[str], evidence: dict[str, Any]
) -> dict[str, Any] | None:
    """The ``acceptance_tests_untouched`` check of an implementation task: it
    must not write an acceptance test file. ``None`` for the test task."""
    acceptance = evidence.get("acceptance") or {}
    if acceptance.get("kind") == ACCEPTANCE_KIND or not acceptance.get("test_files"):
        return None
    written = [
        w.get("path")
        for w in evidence.get("workspace_writes") or []
        if isinstance(w, dict) and w.get("status") == "written"
    ]
    tampered = [p for p in acceptance.get("tampered") or [] if isinstance(p, str)]
    touched = [
        p
        for p in acceptance["test_files"]
        + [t for t in tampered if t not in acceptance["test_files"]]
        if p in set(written) | set(claimed) | set(tampered)
    ]
    if touched:
        restored = [p for p in acceptance.get("restored") or [] if p in touched]
        return {
            "name": CHECK_UNTOUCHED,
            "outcome": "refuted",
            "observation": (
                f"edits the acceptance test {', '.join(touched)}: a change to a "
                "criterion's test is the specification's to decide"
                + (
                    f"; restored from QA's delivery: {', '.join(restored)}"
                    if restored
                    else ""
                )
            ),
        }
    return {
        "name": CHECK_UNTOUCHED,
        "outcome": "pass",
        "observation": "no acceptance test file written",
    }
