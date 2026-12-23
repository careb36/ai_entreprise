"""How many tests a run passed, read from what the daemon observed.

An exit status of 0 says that nothing failed, not that a test passed: most
runners exit 0 when every test was skipped, and several when none exists.
``read`` takes the counts from the runner's own summary in the output the
daemon sent (pytest, unittest, vitest, jest, pest, mocha, Playwright, AVA,
``node --test`` and TAP, bun, deno, Jasmine, Karma, ``go test``,
``cargo test`` and nextest, Maven Surefire, Gradle, ``dotnet test``, PHPUnit,
Minitest, test-unit and RSpec); never from an agent's account of its run.
``from_report`` takes them from a JUnit report the daemon read back, which a
sprint's integration has (``release/suite_baseline``).

``judge`` is what ``tests_run`` and ``required_commands`` say of an exit 0:

- at least one test passed: ``pass``, with the counts;
- none did, and the delivery changes code: ``unverifiable``, with ``cause``
  ``no_tests_ran`` (none existed) or ``no_test_passed`` (all were skipped).
  The gate does not hold these for a person as it does ``no_tests``
  (``test_collection``, a command that looked in the wrong place): a project
  with no suite yet is treated alike whether its runner exits 0 (Go, Cargo,
  Gradle) or no test command is detected (Python, Node). QA sees the
  delivery, and its verdict is not ``verified``;
- none did, and the daemon saw only documentation change: ``pass``, saying so;
- the count cannot be read (a custom command, a runner told to be quiet):
  ``pass``, and the observation says that the count is unknown (POSITIONING
  rule 7). The exit status of a command a person configured is still an
  observation; what cannot be claimed is a number. When the delivery itself
  changed that command, ``test_harness`` holds it for a person.

ISO/IEC/IEEE 29119-3 draws the same line in a test completion report: tests
executed, tests not executed, and results not recorded are three things.

``counted_command`` makes the two stacks whose default output has no counts
print them: ``go test -v`` and Maven without ``-q``.
"""

from __future__ import annotations

import re
from typing import Any

from services.contracts.verdicts import VERDICT_UNVERIFIABLE
from services.evidence import observation_texts, required_checks

NO_TESTS_RAN = "no_tests_ran"
NO_TEST_PASSED = "no_test_passed"
_PASSED, _FAILED, _SKIPPED = "passed", "failed", "skipped"
# The words the runners count with; a word outside the map makes a line
# something else than a summary.
_WORDS = {
    **dict.fromkeys(("passed", "passing", "pass", "xpassed", "flaky"), _PASSED),
    **dict.fromkeys(
        ("failed", "failing", "fail", "error", "errors", "interrupted"), _FAILED
    ),
    **dict.fromkeys(
        ("skipped", "skip", "pending", "todo", "xfailed", "incomplete", "did not run"),
        _SKIPPED,
    ),
    **dict.fromkeys(
        ("warning", "warnings", "deselected", "rerun", "total", "expected fail"), None
    ),
}
# A summary line is short; a longer one is not matched, so its cost is bounded.
MAX_LINE = 400
_BLANKS = re.compile(r"\s+")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_COUNT = r"\d+ [a-z][a-z ]*?"
# ``1 passed, 2 skipped in 0.04s``, ``  1 passing (1ms)``, ``  1 passed (6s)``,
# `` 1 pass``, ``  3 tests passed``.
_LIST = re.compile(
    rf"^\s*=*\s*({_COUNT}(?:, {_COUNT})*)(?: in \d[\d.]*s(?: \([\d:]+\))?| \([\d.]+\s*\w+\))?\s*=*\s*$"
)
# jest ``Tests:       1 skipped, 1 passed, 2 total``, vitest ``Tests  1 passed
# | 1 skipped (2)``, pest ``Tests:    1 skipped, 3 passed (5 assertions)``.
_TESTS = re.compile(
    rf"(?:^|\s)Tests:?\s+({_COUNT}(?:\s*[|,]\s*{_COUNT})*)(?:\s*\(\d+(?: assertions?)?\))?\s*$"
)
_NONE = re.compile(
    r"^\s*(?:\[\w+\]\s*)?=*\s*(?:no tests ran\b|NO TESTS RAN\b|No tests? found\b"
    r"|No test files found\b|No tests executed!|No examples found\.|No tests to run\."
    r"|Tests are skipped\.|No test is available in\b|Tests\s+no tests\b"
    r"|> Task \S*[tT]est NO-SOURCE|\?\s+\S+\s+\[no test files\]"
    r"|ok\s+\S+\s+\S+\s+\[no tests to run\])"
)
_TAP = re.compile(r"^(?:ℹ|#)\s+(pass|fail|skipped|skip|todo|cancelled)\s+(\d+)\s*$")
_GO_CASE = re.compile(r"^\s*--- (PASS|FAIL|SKIP): \S")
_GO_PACKAGE = re.compile(r"^ok\s+\S+\s+(?:\(cached\)|[\d.]+s)")
_GRADLE_RAN = re.compile(r"^> Task \S*[tT]est(?: UP-TO-DATE| FROM-CACHE)?\s*$")
_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in ")
_UNITTEST_END = re.compile(r"^(?:OK|FAILED)(?: \((.*)\))?\s*$")
_KARMA = re.compile(
    r"Executed (\d+) of \d+(?: \((\d+) FAILED\))?(?: \(skipped (\d+)\))?"
)
# A total, and what of it did not pass: ``(pattern, failed groups, skipped groups)``.
_TOTALS: tuple[tuple[re.Pattern[str], tuple[int, ...], tuple[int, ...]], ...] = (
    # Surefire's totals; a class's line goes on with ``Time elapsed``.
    (
        re.compile(
            r"^(?:\[\w+\]\s*)?Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)\s*$"
        ),
        (2, 3),
        (4,),
    ),
    # Minitest, then test-unit.
    (
        re.compile(
            r"^(\d+) (?:runs|tests), \d+ assertions, (\d+) failures, (\d+) errors, (\d+) skips"
        ),
        (2, 3),
        (4,),
    ),
    (
        re.compile(
            r"^(\d+) tests, \d+ assertions, (\d+) failures, (\d+) errors, (\d+) pendings, (\d+) omissions"
        ),
        (2, 3),
        (4, 5),
    ),
    # RSpec and Jasmine.
    (
        re.compile(
            r"^(\d+) (?:examples?|specs?), (\d+) failures?(?:, (\d+) pending(?: specs?)?)?"
        ),
        (2,),
        (3,),
    ),
    # dotnet's terminal logger.
    (
        re.compile(
            r"^\s*Test summary: total: (\d+), failed: (\d+), succeeded: \d+, skipped: (\d+)"
        ),
        (2,),
        (3,),
    ),
    # PHPUnit when everything passed; gotestsum; Gradle when something failed.
    (re.compile(r"^OK \((\d+) tests?, \d+ assertions?\)"), (), ()),
    (
        re.compile(r"^DONE (\d+) tests?(?:, (\d+) skipped)?(?:, (\d+) failures?)?"),
        (3,),
        (2,),
    ),
    (
        re.compile(r"^(\d+) tests? completed(?:, (\d+) failed)?(?:, (\d+) skipped)?"),
        (2,),
        (3,),
    ),
)
# Every count is named: ``(pattern, passed, failed, skipped)`` groups.
_NAMED: tuple[tuple[re.Pattern[str], int, int, int], ...] = (
    (
        re.compile(
            r"^\s*test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored;"
        ),
        1,
        2,
        3,
    ),
    (
        re.compile(
            r"^\s*(?:ok|FAILED) \| (\d+) passed.*? \| (\d+) failed(?: \| (\d+) ignored)?"
        ),
        1,
        2,
        3,
    ),
    (
        re.compile(
            r"^\s*Summary \[.*?\] \d+ tests? run: (\d+) passed(?:.*?, (\d+) failed)?(?:.*?, (\d+) skipped)?"
        ),
        1,
        2,
        3,
    ),
    (
        re.compile(
            r"^\s*(?:Passed|Failed|Skipped)!\s+- Failed:\s+(\d+), Passed:\s+(\d+), Skipped:\s+(\d+),"
        ),
        2,
        1,
        3,
    ),
)
_PHPUNIT = re.compile(r"^Tests: (\d+), Assertions: \d+(?:, (.*?))?\.?\s*$")
_PHPUNIT_FAILED = ("Failures", "Errors")
_PHPUNIT_SKIPPED = ("Skipped", "Incomplete")
# pytest told to be quiet twice prints no summary, only its progress.
_PROGRESS = re.compile(r"^([.sxXFE]+)\s*\[\s*\d+%\]\s*$")
_MVN_QUIET = re.compile(r"(\bmvnw?\b[^;&|]*?)\s(?:-q|--quiet)(?=\s|$)")


def _number(match: re.Match[str], group: int) -> int:
    return int(match.group(group) or 0)


def _words(text: str) -> dict[str, int] | None:
    """The counts of ``1 passed, 2 skipped``; ``None`` when a word is unknown."""
    found = {_PASSED: 0, _FAILED: 0, _SKIPPED: 0}
    said = False
    for part in re.split(r"\s*[|,]\s*", text.strip()):
        number, _, word = part.partition(" ")
        word = re.sub(r"^(?:tests?|subtests?) ", "", word.strip())
        if word not in _WORDS:
            return None
        kind = _WORDS[word]
        if kind:
            found[kind] += int(number)
            said = said or kind != _FAILED or int(number) > 0
    return found if said else None


def _named_counts(text: str | None) -> dict[str, int]:
    """``Failures: 1, Skipped: 2`` or ``failures=1, skipped=2`` as a dict."""
    return {
        name.strip(): int(number)
        for name, number in re.findall(
            r"([A-Za-z][A-Za-z ]*?)\s*[:=]\s*(\d+)", text or ""
        )
    }


def _line(line: str) -> dict[str, int] | None:
    """The counts one summary line states, or ``None``."""
    for pattern, passed, failed, skipped in _NAMED:
        if match := pattern.match(line):
            return {
                _PASSED: _number(match, passed),
                _FAILED: _number(match, failed),
                _SKIPPED: _number(match, skipped),
            }
    for pattern, failures, skips in _TOTALS:
        if match := pattern.match(line):
            failed = sum(_number(match, g) for g in failures)
            skipped = sum(_number(match, g) for g in skips)
            passed = max(int(match.group(1)) - failed - skipped, 0)
            return {_PASSED: passed, _FAILED: failed, _SKIPPED: skipped}
    if match := _PHPUNIT.match(line):
        named = _named_counts(match.group(2))
        failed = sum(named.get(k, 0) for k in _PHPUNIT_FAILED)
        skipped = sum(named.get(k, 0) for k in _PHPUNIT_SKIPPED)
        passed = max(int(match.group(1)) - failed - skipped, 0)
        return {_PASSED: passed, _FAILED: failed, _SKIPPED: skipped}
    if match := _TAP.match(line):
        kind = {"pass": _PASSED, "fail": _FAILED, "cancelled": _FAILED}.get(
            match.group(1), _SKIPPED
        )
        return {_PASSED: 0, _FAILED: 0, _SKIPPED: 0} | {kind: int(match.group(2))}
    if match := _GO_CASE.match(line):
        kind = {"PASS": _PASSED, "FAIL": _FAILED, "SKIP": _SKIPPED}[match.group(1)]
        return {_PASSED: 0, _FAILED: 0, _SKIPPED: 0} | {kind: 1}
    if match := _LIST.match(line) or _TESTS.search(line):
        return _words(match.group(1))
    return None


def _unittest(total: int, detail: str | None) -> dict[str, int]:
    named = _named_counts(detail)
    failed = named.get("failures", 0) + named.get("errors", 0)
    skipped = named.get("skipped", 0) + named.get("expected failures", 0)
    passed = max(total - failed - skipped, 0)
    return {_PASSED: passed, _FAILED: failed, _SKIPPED: skipped}


def read(output: str | None) -> dict[str, int | None] | None:
    """``{"passed", "failed", "skipped"}`` as the runners' summaries in
    *output* state them, added up over every runner the command ran.

    ``passed`` is ``None`` when a runner says it ran tests but not how many
    passed (``go test`` without ``-v``, Gradle). ``None`` alone when no
    summary was recognised: unknown, which is neither zero nor some.
    """
    total = {_PASSED: 0, _FAILED: 0, _SKIPPED: 0}
    stated = none = go_cases = uncounted = False
    ran: int | None = None
    karma: re.Match[str] | None = None
    progress = ""
    for raw in re.split(r"[\r\n]+", _ANSI.sub("", output or "")):
        line = raw.rstrip()
        if not line or len(line) > MAX_LINE:
            continue
        line = _BLANKS.sub(" ", line)
        found = None
        if _NONE.match(line):
            none = True
        elif match := _UNITTEST_RAN.match(line):
            ran = int(match.group(1))
        elif ran is not None and (match := _UNITTEST_END.match(line)):
            found, ran = _unittest(ran, match.group(1)), None
        elif match := _KARMA.search(line):
            karma = match  # Printed again after each test: the last one counts.
        elif match := _PROGRESS.match(line):
            progress += match.group(1)
        elif _GO_PACKAGE.match(line) or _GRADLE_RAN.match(line):
            uncounted = True
        else:
            found = _line(line)
            go_cases = go_cases or bool(_GO_CASE.match(line))
        if found:
            stated = True
            total = {k: total[k] + found[k] for k in total}
    if karma:
        stated = True
        total[_PASSED] += max(int(karma.group(1)) - _number(karma, 2), 0)
        total[_FAILED] += _number(karma, 2)
        total[_SKIPPED] += _number(karma, 3)
    if not stated and progress:
        stated = True
        total[_PASSED] = sum(progress.count(c) for c in ".X")
        total[_FAILED] = sum(progress.count(c) for c in "FE")
        total[_SKIPPED] = sum(progress.count(c) for c in "sx")
    unknown = uncounted and not go_cases and not total[_PASSED]
    # Only failures were counted: what passed was not said.
    unknown = unknown or bool(total[_FAILED] and not total[_PASSED] and not none)
    if not (stated or none or uncounted):
        return None
    return {**total, _PASSED: None if unknown else total[_PASSED]}


def from_report(outcomes: dict[str, str]) -> dict[str, int]:
    """The counts of a JUnit report's cases (``pass``, ``fail``, ``skip``)."""
    values = list(outcomes.values())
    return {
        _PASSED: values.count("pass"),
        _FAILED: values.count("fail"),
        _SKIPPED: values.count("skip"),
    }


def of(run: dict[str, Any] | None) -> dict[str, int | None] | None:
    """A recorded run's counts: the ones read from its whole output when it
    was recorded, else what the tail kept says."""
    run = run or {}
    if "counts" in run:
        return run["counts"] if isinstance(run["counts"], dict) else None
    return read(run.get("output_tail"))


def none_passed(run: dict[str, Any] | None) -> bool:
    """Whether the run is known to have passed no test."""
    counts = of(run)
    return counts is not None and counts.get(_PASSED) == 0


def shows_tests(run: dict[str, Any] | None) -> bool:
    """Whether a run is an observation of tests: at least one passed, or it
    ended otherwise than with an exit 0, which some test or error decided."""
    counts, code = of(run), (run or {}).get("exit_code")
    return bool(code) or bool(counts and counts.get(_PASSED))


def record(evidence: dict[str, Any], output: str) -> None:
    """Keep the counts of the whole *output* on ``test_run``. The platform's
    own ``ci`` conclusion for a run that passed no test becomes ``neutral``:
    it does not evidence a claim that the tests pass."""
    run = evidence.get("test_run")
    if not isinstance(run, dict):
        return
    run["counts"] = read(output)
    ci = evidence.get("ci")
    if (
        run.get("exit_code") == 0
        and none_passed(run)
        and isinstance(ci, dict)
        and ci.get("conclusion") == "success"
    ):
        ci["conclusion"] = "neutral"


def counted_command(command: str) -> str:
    """*command* asked to say how many tests ran, where a flag does it."""
    if re.search(r"\bgo test\b", command) and "-v" not in command.split():
        return re.sub(r"\bgo test\b", "go test -v", command, count=1)
    return _MVN_QUIET.sub(r"\1", command)


def _changes_code(evidence: dict[str, Any] | None, folder: str) -> bool:
    """Whether the daemon saw code change (in *folder*, when it names one);
    without its report of the writes, yes: nothing shows otherwise."""
    writes = (evidence or {}).get("workspace_writes")
    if not isinstance(writes, list):
        return True
    prefix = f"{folder.strip('/')}/" if folder.strip("/") else ""
    paths = [w["path"] for w in writes if isinstance(w, dict) and w.get("path")]
    return any(p.startswith(prefix) for p in required_checks.code_paths(paths))


def _said(counts: dict[str, int | None]) -> str:
    parts = [f"{counts.get(_PASSED) or 0} passed"]
    parts += [f"{counts[k]} {k}" for k in (_FAILED, _SKIPPED) if counts.get(k)]
    return ", ".join(parts)


def judge(
    run: dict[str, Any],
    evidence: dict[str, Any] | None,
    target: str,
    truncated: str = "",
) -> dict[str, Any]:
    """``outcome``, ``observation``, ``counts`` and, when no test passed,
    ``cause`` of a test command that exited 0. *truncated* says that its
    output was cut, at the end of the observation."""
    counts = of(run)
    if counts is None or counts.get(_PASSED) is None:
        return {
            "outcome": "pass",
            "observation": observation_texts.tests_uncounted(target, truncated),
            "counts": counts,
        }
    if counts[_PASSED]:
        return {
            "outcome": "pass",
            "observation": observation_texts.tests_passed(
                target, _said(counts), counts, truncated
            ),
            "counts": counts,
        }
    skipped = counts.get(_SKIPPED)
    if not _changes_code(evidence, str(run.get("folder") or "")):
        where = f" in {run['folder']}/" if run.get("folder") else ""
        return {
            "outcome": "pass",
            "observation": observation_texts.tests_none_passed(
                target, skipped, truncated, no_code=True, where=where
            ),
            "counts": counts,
        }
    return {
        "outcome": VERDICT_UNVERIFIABLE,
        "cause": NO_TEST_PASSED if skipped else NO_TESTS_RAN,
        "observation": observation_texts.tests_none_passed(
            target, skipped, truncated, no_code=False
        ),
        "counts": counts,
    }


__all__ = [
    "NO_TESTS_RAN",
    "NO_TEST_PASSED",
    "counted_command",
    "from_report",
    "judge",
    "none_passed",
    "of",
    "read",
    "record",
    "shows_tests",
]
