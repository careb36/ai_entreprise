"""A test command that found no tests is configuration, not failed code
(``services/evidence/test_collection.py``).

The self-hosting owner action's run 2 (2026-11-24, #701: company 3, sprint
9) ran ``python -m pytest -p no:cacheprovider tests -v`` at the root while the
plan's tests were in ``backend/tests``. Every delivery's reply was pytest's
exit 4, ``file or directory not found: tests``; ``tests_run`` refuted it as
"tests failed" and the gate asked for code reworks. The reply below is that
verification's (#117) ``test_run``, as the daemon reported it.
"""

from uuid import uuid4

import pytest
from models import Company
from models.agent_run import AgentRun
from services.evidence import (
    command_runs,
    criteria_tests,
    delivery_gate,
    test_collection,
    test_counts,
)
from services.evidence.verification import check_tests_run, verify_agent_run

RUN2_OUTPUT = (
    "============================= test session starts ==============================\n"
    "platform linux -- Python 3.12.16, pytest-8.3.5, pluggy-1.7.0 -- /usr/local/bin/python\n"
    "rootdir: /workspace\n"
    "plugins: platformdirs-4.14.8, anyio-4.16.0\n"
    "collecting ... collected 0 items\n\n"
    "============================ no tests ran in 0.01s =============================\n"
    "ERROR: file or directory not found: tests\n\n"
)
RUN2_TEST_RUN = {
    "command": "python -m pytest -p no:cacheprovider tests -v",
    "exit_code": 4,
    "output_tail": RUN2_OUTPUT,
    "timed_out": False,
    "reason": None,
}
NO_TESTS_COLLECTED = (
    "============================= test session starts ==============================\n"
    "collected 0 items\n\n"
    "============================ no tests ran in 0.02s =============================\n"
)


def test_run2s_reply_is_unverifiable_with_the_path_not_refuted():
    check = check_tests_run({"test_run": dict(RUN2_TEST_RUN)})
    assert check["outcome"] == "unverifiable"
    assert check["cause"] == test_collection.CAUSE
    assert check["observation"].startswith(
        "the test command found no tests at tests (file or directory not found)"
    )
    assert "exited 4" in check["observation"]


def test_pytest_exit_5_names_the_paths_of_the_command():
    run = {
        "command": "python -m pytest -q -p no:cacheprovider tests/unit tests/api",
        "exit_code": 5,
        "output_tail": NO_TESTS_COLLECTED,
    }
    assert test_collection.no_tests(run) == (
        "the test command found no tests at tests/unit, tests/api (pytest collected 0 items)"
    )
    check = check_tests_run({"test_run": run})
    assert (check["outcome"], check["cause"]) == ("unverifiable", "no_tests")


def test_a_command_without_paths_names_the_folder_it_ran_in():
    run = {"command": "pytest -q", "exit_code": 5, "output_tail": NO_TESTS_COLLECTED}
    assert "at the root (the folder it ran in)" in test_collection.no_tests(run)


def test_a_usage_error_is_configuration_too():
    run = {
        "command": "python -m pytest --bogus tests",
        "exit_code": 4,
        "output_tail": "ERROR: usage: __main__.py [options] [file_or_dir]\n"
        "__main__.py: error: unrecognized arguments: --bogus\n",
    }
    assert "usage error" in test_collection.no_tests(run)


def test_a_conftest_that_does_not_import_is_still_the_codes():
    # pytest also exits 4 when conftest.py fails to import: the delivery's code.
    run = {
        "command": "python -m pytest -q tests",
        "exit_code": 4,
        "output_tail": "ImportError while loading conftest '/workspace/tests/conftest.py'.\n"
        "tests/conftest.py:1: in <module>\n    import app\nE   ModuleNotFoundError: No module named 'app'\n",
    }
    assert test_collection.no_tests(run) is None
    assert check_tests_run({"test_run": run})["outcome"] == "refuted"


@pytest.mark.parametrize(
    "command,output",
    [
        (
            "npx jest",
            "No tests found, exiting with code 1\nRun with `--passWithNoTests` to exit with code 0",
        ),
        ("npx vitest run", "No test files found, exiting with code 1\n"),
    ],
)
def test_jest_and_vitest_saying_no_tests_are_configuration(command, output):
    check = check_tests_run(
        {"test_run": {"command": command, "exit_code": 1, "output_tail": output}}
    )
    assert (check["outcome"], check.get("cause")) == ("unverifiable", "no_tests")


@pytest.mark.parametrize(
    "run",
    [
        {
            "command": "python -m pytest -q tests",
            "exit_code": 1,
            "output_tail": "1 failed, 2 passed",
        },
        {
            "command": "python -m pytest -q tests",
            "exit_code": 0,
            "output_tail": "3 passed",
        },
        {
            "command": "make test",
            "exit_code": 5,
            "output_tail": "make: *** [test] Error 5",
        },
    ],
)
def test_failed_passed_or_other_runners_are_judged_as_before(run):
    assert test_collection.no_tests(run) is None
    assert check_tests_run({"test_run": run}).get("cause") is None


def test_a_folder_suite_that_found_no_tests_is_named_with_its_folder():
    suite = {
        "kind": "suite",
        "folder": "backend",
        "command": "PYTHONPATH=.:app poetry run python -m pytest tests -q -p no:cacheprovider",
        "exit_code": 5,
        "output_tail": NO_TESTS_COLLECTED,
    }
    outcome, text = command_runs.outcome_of(suite, {})
    assert outcome == "unverifiable"
    assert "the test command found no tests at backend/tests" in text
    # The folders' suites read together (delivery_suites.summarise): no exit status.
    evidence = {
        "test_run": {
            "summary_of": "command_runs",
            "command": suite["command"],
            "exit_code": None,
        },
        "command_runs": [suite],
    }
    check = check_tests_run(evidence)
    assert (check["outcome"], check["cause"]) == ("unverifiable", "no_tests")
    assert "backend/tests" in check["observation"]


def test_a_failed_suite_beside_wins_over_one_that_found_nothing():
    evidence = {
        "test_run": {
            "summary_of": "command_runs",
            "command": "x",
            "exit_code": 1,
            "output_tail": "1 failed",
        },
        "command_runs": [
            {"kind": "suite", "folder": "a", "command": "pytest", "exit_code": 5}
        ],
    }
    assert check_tests_run(evidence)["outcome"] == "refuted"


class _Verification:
    def __init__(self, checks):
        self.checks = checks
        self.evidence = {}


def _gate(monkeypatch, checks):
    monkeypatch.setattr(
        delivery_gate, "latest_verification", lambda *a: _Verification(checks)
    )
    return delivery_gate.gate(None, 1, 1)


def test_the_gate_names_a_platform_problem_not_a_code_rework(monkeypatch):
    found = check_tests_run({"test_run": dict(RUN2_TEST_RUN)})
    # Run 2's task 40 also had the acceptance test "edited"; no test could run.
    edited = {
        "name": "acceptance_tests_untouched",
        "outcome": "refuted",
        "observation": "edits x",
    }
    problem, observation = _gate(monkeypatch, [edited, found])
    assert problem == delivery_gate.TESTS_NOT_FOUND
    assert problem in delivery_gate.PLATFORM_PROBLEMS
    assert problem not in delivery_gate.CODE_PROBLEMS
    assert "found no tests at tests" in observation


def test_an_unverifiable_test_run_for_another_reason_still_goes_to_qa(monkeypatch):
    not_run = check_tests_run(
        {"test_run": {"command": "pytest", "reason": "no test command"}}
    )
    assert not_run["outcome"] == "unverifiable" and "cause" not in not_run
    assert _gate(monkeypatch, [not_run]) is None


# How many tests a run that exited 0 passed (``services/evidence/test_counts.py``).
#
# ``RECORDED`` are the ends of real runs, made for this table with small projects
# on 2026-12-22 (pytest 9.2, unittest, Go 1.24, Cargo, Node 22, bun 1.4, Jest
# 29.7, Vitest 3.2, Mocha 11.7, Playwright 1.55, Maven Surefire, Gradle,
# Minitest, RSpec). ``DOCUMENTED`` are lines from the documentation of the
# runners that could not run here (PHPUnit, dotnet, Karma, deno, nextest).

# name: (command, output, (passed, failed, skipped))
RECORDED = {
    "pytest -q": (
        "python -m pytest -q",
        (".sx                                                                      [100%]\n"
        "1 passed, 1 skipped, 1 xfailed in 0.04s\n"),
        (1, 0, 2),
    ),
    "pytest -v": (
        "python -m pytest -v",
        ("collecting ... collected 3 items\n\nmix/test_a.py::test_ok PASSED     [ 33%]\n"
        "mix/test_a.py::test_s SKIPPED (x)       [ 66%]\nmix/test_a.py::test_xf XFAIL     [100%]\n\n"
        "=================== 1 passed, 1 skipped, 1 xfailed in 0.04s ====================\n"),
        (1, 0, 2),
    ),
    "pytest, all skipped": (
        "python -m pytest -q",
        "ss                                                                       [100%]\n2 skipped in 0.00s\n",
        (0, 0, 2),
    ),
    "pytest quiet twice": (
        "python -m pytest -q",
        ".sx                                                                      [100%]\n",
        (1, 0, 2),
    ),
    "pytest quiet twice, all skipped": (
        "python -m pytest -q",
        "ss                                                                       [100%]\n",
        (0, 0, 2),
    ),
    "unittest": (
        "python -m unittest",
        ".s\n----------------------------------------------------------------------\nRan 2 tests in 0.000s\n\nOK (skipped=1)\n",
        (1, 0, 1),
    ),
    "go without -v": (
        "go test ./...",
        "ok  \tx/a\t0.002s\n?   \tx/b\t[no test files]\nok  \tx/c\t0.001s\n",
        (None, 0, 0),
    ),
    "go, no test files": ("go test ./b", "?   \tx/b\t[no test files]\n", (0, 0, 0)),
    "go -v": (
        "go test -v ./...",
        ("=== RUN   TestOk\n--- PASS: TestOk (0.00s)\n=== RUN   TestS\n    a_test.go:4: x\n--- SKIP: TestS (0.00s)\nPASS\n"
        "ok  \tx/a\t0.002s\n?   \tx/b\t[no test files]\n"),
        (1, 0, 1),
    ),
    "go -v, all skipped": (
        "go test -v ./c",
        "=== RUN   TestS\n    c_test.go:3: x\n--- SKIP: TestS (0.00s)\nPASS\nok  \tx/c\t(cached)\n",
        (0, 0, 1),
    ),
    "cargo": (
        "cargo test",
        ("running 2 tests\ntest tests::ig ... ignored\ntest tests::ok ... ok\n\n"
        "test result: ok. 1 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s\n\n"
        "   Doc-tests rs\n\nrunning 0 tests\n\n"
        "test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n"),
        (1, 0, 1),
    ),
    "cargo, none": (
        "cargo test",
        "running 0 tests\n\ntest result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n",
        (0, 0, 0),
    ),
    "node --test": (
        "node --test",
        "1..3\n# tests 3\n# suites 0\n# pass 1\n# fail 0\n# cancelled 0\n# skipped 1\n# todo 1\n# duration_ms 54.071134\n",
        (1, 0, 2),
    ),
    "node --test, none": (
        "node --test",
        "TAP version 13\n1..0\n# tests 0\n# suites 0\n# pass 0\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0\n",
        (0, 0, 0),
    ),
    "bun": (
        "bun test",
        "bun test v1.4.4 (38afee6c8)\n\n 1 pass\n 1 skip\n 0 fail\nRan 2 tests across 1 file. [140.00ms]\n",
        (1, 0, 1),
    ),
    "jest": (
        "npx jest",
        "Test Suites: 1 passed, 1 total\nTests:       1 skipped, 1 passed, 2 total\nSnapshots:   0 total\n",
        (1, 0, 1),
    ),
    "jest, all skipped": (
        "npx jest",
        "Test Suites: 1 skipped, 0 of 1 total\nTests:       1 skipped, 1 total\nSnapshots:   0 total\n",
        (0, 0, 1),
    ),
    "jest, none allowed": (
        "npx jest --passWithNoTests",
        "No tests found, exiting with code 0\n",
        (0, 0, 0),
    ),
    "vitest": (
        "npx vitest run",
        (" ✓ a.test.js (3 tests | 2 skipped) 1ms\n\n Test Files  1 passed (1)\n"
        "      Tests  1 passed | 1 skipped | 1 todo (3)\n   Start at  02:29:42\n"),
        (1, 0, 2),
    ),
    "vitest in colour, all skipped": (
        "npx vitest run",
        ("\x1b[2m Test Files \x1b[22m \x1b[33m1 skipped\x1b[39m\x1b[90m (1)\x1b[39m\n"
        "\x1b[2m      Tests \x1b[22m \x1b[33m1 skipped\x1b[39m\x1b[90m (1)\x1b[39m\n"),
        (0, 0, 1),
    ),
    "vitest, none allowed": (
        "npx vitest run --passWithNoTests",
        "No test files found, exiting with code 0\n\ninclude: **/*.{test,spec}.?(c|m)[jt]s?(x)\n",
        (0, 0, 0),
    ),
    "mocha": ("npx mocha", "  ✔ ok\n  - s\n\n  1 passing (1ms)\n  1 pending\n", (1, 0, 1)),
    "mocha, all skipped": ("npx mocha", "  - s\n\n  0 passing (1ms)\n  1 pending\n", (0, 0, 1)),
    "playwright": (
        "npx playwright test",
        ("Running 2 tests using 1 worker\n\n  ✓  1 pw/a.spec.js:1:42 › ok (5ms)\n  -  2 pw/a.spec.js:1:65 › s\n\n"
        "  1 skipped\n  1 passed (613ms)\n"),
        (1, 0, 1),
    ),
    "maven": (
        "mvn test",
        ("[INFO] Running ATest\n[WARNING] Tests run: 2, Failures: 0, Errors: 0, Skipped: 1, Time elapsed: 0.096 s -- in ATest\n"
        "[INFO] \n[INFO] Results:\n[INFO] \n[WARNING] Tests run: 2, Failures: 0, Errors: 0, Skipped: 1\n[INFO] BUILD SUCCESS\n"),
        (1, 0, 1),
    ),
    "maven, quiet": ("mvn -q test", "", None),
    "gradle": (
        "gradle test",
        "> Task :compileTestJava\n> Task :processTestResources NO-SOURCE\n> Task :testClasses\n\n> Task :test\n\nBUILD SUCCESSFUL in 3s\n",
        (None, 0, 0),
    ),
    "gradle, none": (
        "gradle test",
        "> Task :compileTestJava NO-SOURCE\n> Task :testClasses UP-TO-DATE\n> Task :test NO-SOURCE\n\nBUILD SUCCESSFUL in 1s\n",
        (0, 0, 0),
    ),
    "minitest": (
        "ruby t.rb",
        "Finished in 0.001032s, 1938.8788 runs/s, 969.4394 assertions/s.\n\n2 runs, 1 assertions, 0 failures, 0 errors, 1 skips\n",
        (1, 0, 1),
    ),
    "rspec": (
        "bundle exec rspec",
        "Finished in 0.00243 seconds (files took 0.25416 seconds to load)\n2 examples, 0 failures, 1 pending\n",
        (1, 0, 1),
    ),
    "rspec, none": (
        "bundle exec rspec",
        "No examples found.\n\n\nFinished in 0.00022 seconds\n0 examples, 0 failures\n",
        (0, 0, 0),
    ),
}  # fmt: skip
DOCUMENTED = {
    "phpunit": ("vendor/bin/phpunit", "OK (3 tests, 5 assertions)\n", (3, 0, 0)),
    "phpunit with skips": (
        "vendor/bin/phpunit",
        "OK, but some tests were skipped!\nTests: 3, Assertions: 2, Skipped: 1.\n",
        (2, 0, 1),
    ),
    "phpunit, none": ("vendor/bin/phpunit", "No tests executed!\n", (0, 0, 0)),
    "pest": ("vendor/bin/pest", "  Tests:    1 skipped, 3 passed (5 assertions)\n", (3, 0, 1)),
    "dotnet": (
        "dotnet test",
        "Passed!  - Failed:     0, Passed:     3, Skipped:     1, Total:     4, Duration: 5 ms - x.dll (net8.0)\n",
        (3, 0, 1),
    ),
    "dotnet terminal logger": (
        "dotnet test",
        "Test summary: total: 4, failed: 0, succeeded: 3, skipped: 1, duration: 1.2s\n",
        (3, 0, 1),
    ),
    "karma prints its progress": (
        "npm test",
        "Chrome (Linux): Executed 1 of 3 SUCCESS (0 secs)\rChrome (Linux): Executed 2 of 3 (skipped 1) SUCCESS (0.01 secs)\n",
        (2, 0, 1),
    ),
    "deno": ("deno test", "ok | 3 passed | 0 failed | 1 ignored (12ms)\n", (3, 0, 1)),
    "nextest": (
        "cargo nextest run",
        "     Summary [   0.013s] 3 tests run: 3 passed, 1 skipped\n",
        (3, 0, 1),
    ),
    "two runners": (
        "pytest -q && npx jest",
        "2 skipped in 0.00s\nTests:       4 passed, 4 total\n",
        (4, 0, 2),
    ),
    "a long pytest run": (
        "pytest",
        "==== 5 failed, 200 passed, 2 warnings, 1 error in 61.02s (0:01:01) ====\n",
        (200, 6, 0),
    ),
    "a custom command": ("./check.sh", "all good\n", None),
    "a linter's counts are no tests": ("npm run lint", "0 errors\n2 files formatted\n", None),
}  # fmt: skip
CASES = {**RECORDED, **DOCUMENTED}
CODE = [{"path": "src/app.py", "status": "written"}]
DOCS = [{"path": "docs/guide.md", "status": "written"}]


def _counts(expected):
    return expected and dict(
        zip(("passed", "failed", "skipped"), expected, strict=True)
    )


def _run(output: str, command: str = "pytest", **extra) -> dict:
    run = {"command": command, "exit_code": 0, "output_tail": output, **extra}
    return {"test_run": run, "workspace_writes": CODE}


@pytest.mark.parametrize("name", CASES)
def test_the_counts_are_the_runners_own(name):
    _command, output, expected = CASES[name]
    assert test_counts.read(output) == _counts(expected)


@pytest.mark.parametrize("name", [n for n in CASES if "failed" not in CASES[n][1][:12]])
def test_an_exit_0_passes_on_a_passed_test_or_says_the_count_is_unknown(name):
    command, output, expected = CASES[name]
    check = check_tests_run(_run(output, command))
    if expected and expected[0] == 0:
        assert check["outcome"] == "unverifiable"
        cause = "no_test_passed" if expected[2] else "no_tests_ran"
        assert check["cause"] == cause
        return
    assert check["outcome"] == "pass" and "cause" not in check
    if expected is None or expected[0] is None:
        assert "how many tests passed is unknown" in check["observation"]
    else:
        assert f"{expected[0]} passed" in check["observation"]


def test_a_documentation_delivery_needs_no_passing_test():
    evidence = _run("2 skipped in 0.01s") | {"workspace_writes": DOCS}
    check = check_tests_run(evidence)
    assert check["outcome"] == "pass"
    assert "no test passed (2 skipped)" in check["observation"]
    # Without the daemon's report of the writes nothing says it is only prose.
    del evidence["workspace_writes"]
    assert check_tests_run(evidence)["outcome"] == "unverifiable"


def test_a_project_without_a_suite_is_not_held_as_a_wrong_command_is(monkeypatch):
    """Go, Cargo and Gradle exit 0 with no test: unverifiable like a project
    with no test command, and QA still sees the delivery."""
    check = check_tests_run(_run("?   \tx\t[no test files]\n", "go test ./..."))

    class Verification:
        checks, evidence = [check], {}

    monkeypatch.setattr(delivery_gate, "latest_verification", lambda *a: Verification)
    assert check["outcome"] == "unverifiable"
    assert delivery_gate.gate(None, 1, 1) is None


def test_the_runners_with_no_counts_are_asked_for_them():
    for command, asked in (
        ("go test ./...", "go test -v ./..."),
        ("cd api && go test -race ./...", "cd api && go test -v -race ./..."),
        ("go test -v ./...", "go test -v ./..."),
        ("mvn -q test", "mvn test"),
        ("./mvnw -B -q test", "./mvnw -B test"),
        ("npm test --silent", "npm test --silent"),
        ("python -m pytest -q", "python -m pytest -q"),
    ):
        assert test_counts.counted_command(command) == asked


def test_the_counts_come_from_the_whole_output_not_its_tail():
    evidence = {
        "test_run": {"command": "x", "exit_code": 0, "output_tail": "the end"},
        "ci": {"source": "workspace daemon", "conclusion": "success"},
    }
    criteria_tests.record_results(evidence, "3 passed in 0.1s\n" + "x\n" * 5000)
    assert evidence["test_run"]["counts"]["passed"] == 3
    assert evidence["ci"]["conclusion"] == "success"
    assert "3 passed" in check_tests_run(evidence)["observation"]


def _verified(session, evidence: dict, summary: str):
    company = Company(company_name=f"Counts {uuid4().hex[:6]}")
    session.add(company)
    session.commit()
    run = AgentRun(
        company_id=company.id,
        external_ref=f"task-{uuid4().hex[:6]}",
        producer="le-fabrique-task-worker",
        claims={"files": ["src/app.py"], "summary": summary},
        artifact_text="# Artifact: src/app.py\nx = 1\n",
        artifact_digest="d",
        artifact_size=1,
    )
    session.add(run)
    session.commit()
    sha = {"src/app.py": "a" * 64}
    writes = [{"path": "src/app.py", "status": "written", "sha256": "a" * 64}]
    return verify_agent_run(
        session, run, evidence | {"workspace_writes": writes, "expected": sha}
    )


def test_a_run_of_skipped_tests_does_not_evidence_a_claim(sqlite_session):
    evidence = _run("2 skipped in 0.01s")
    evidence["ci"] = {"source": "workspace daemon", "conclusion": "success"}
    criteria_tests.record_results(evidence, "2 skipped in 0.01s")
    verification = _verified(sqlite_session, evidence, "Done, all tests pass.")
    outcomes = {c["name"]: c["outcome"] for c in verification.checks}
    assert verification.verdict == "unverifiable"
    assert outcomes["tests_run"] == "unverifiable"
    assert outcomes["claimed_tests_evidenced"] == "unverifiable"


def _suite(folder: str, output: str, **extra) -> dict:
    record = {"kind": "suite", "folder": folder, "command": "pytest -q", "exit_code": 0}
    return record | {"output_tail": output, "counts": test_counts.read(output)} | extra


def test_a_folders_suite_is_judged_on_the_code_changed_in_it():
    written = {"workspace_writes": [{"path": "api/a.py", "status": "written"}]}
    api, web = _suite("api", "3 skipped in 0.1s"), _suite("web", "1 skipped in 0.1s")
    assert command_runs.outcome_of(api, written)[0] == "unverifiable"
    outcome, text = command_runs.outcome_of(web, written)
    assert outcome == "pass" and "changes no code in web/" in text
