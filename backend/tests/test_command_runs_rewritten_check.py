"""A check the delivery rewrote is not evidence about it (sprint 4, 2026-11-23).

A QA task rewrote ``scripts/check_file_sizes.py`` and
``scripts/check_architecture.py``, the every-delivery commands that judged
it. ``command_runs`` refutes such a run whatever it exited, from the paths the
daemon reported writing, never from what the agent declared."""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

import file_diff  # the daemon's module, on sys.path via conftest
import pytest
from models import Company
from models.agent_run import AgentRun
from services.evidence import (
    command_runs,
    harness_configs,
    test_harness,
    verification,
)
from services.evidence.verification import verify_agent_run


def _check(command: str, folder: str = "", exit_code: int = 0) -> dict:
    return {
        "kind": "every_delivery",
        "folder": folder,
        "command": command,
        "exit_code": exit_code,
        "output_tail": "",
    }


def _wrote(*paths: str) -> dict:
    return {"workspace_writes": [{"path": p, "status": "written"} for p in paths]}


def test_a_passing_check_whose_file_the_delivery_rewrote_refutes():
    record = _check("python3 scripts/check_file_sizes.py")
    outcome, text = command_runs.outcome_of(
        record, _wrote("scripts/check_file_sizes.py")
    )
    assert outcome == "refuted"
    assert "the delivery changed scripts/check_file_sizes.py" in text
    assert "not evidence" in text


def test_the_required_commands_check_refutes_and_says_which_file():
    evidence = {
        **_wrote("scripts/check_architecture.py", "backend/app/x.py"),
        "command_runs": [
            _check("python3 scripts/check_architecture.py"),
            _check("python3 scripts/check_frontend_architecture.py"),
        ],
    }
    result = command_runs.check(evidence)
    assert result["outcome"] == "refuted"
    assert [r["outcome"] for r in result["runs"]] == ["refuted", "pass"]
    assert "scripts/check_architecture.py" in result["observation"]


def test_a_check_the_delivery_did_not_touch_is_judged_by_its_exit():
    evidence = _wrote("backend/app/x.py")
    assert (
        command_runs.outcome_of(_check("python3 scripts/check.py"), evidence)[0]
        == "pass"
    )
    failed = _check("python3 scripts/check.py", exit_code=1)
    assert command_runs.outcome_of(failed, evidence)[0] == "refuted"


def test_a_written_file_that_failed_to_write_does_not_count():
    evidence = {
        "workspace_writes": [{"path": "scripts/c.py", "status": "rejected_syntax"}]
    }
    assert (
        command_runs.outcome_of(_check("python3 scripts/c.py"), evidence)[0] == "pass"
    )


def test_only_what_the_daemon_wrote_counts_not_what_the_agent_declared():
    evidence = {"claimed_files": ["scripts/c.py"], "workspace_writes": []}
    assert (
        command_runs.outcome_of(_check("python3 scripts/c.py"), evidence)[0] == "pass"
    )


def test_suites_and_installs_may_change_their_own_files():
    """Tests change with the code they test: the rule is for checks only."""
    evidence = _wrote("tests/test_x.py", "package.json")
    suite = {**_check("python -m pytest tests/test_x.py"), "kind": "suite"}
    install = {**_check("npm ci"), "kind": "install"}
    assert command_runs.outcome_of(suite, evidence)[0] == "pass"
    assert command_runs.outcome_of(install, evidence)[0] == "pass"


def test_the_command_files_are_resolved_from_the_check_folder():
    assert command_runs.command_files("node ./lint.mjs --fix", "frontend") == [
        "frontend/lint.mjs"
    ]
    assert command_runs.command_files("bash 'scripts/a b.sh' x.txt") == [
        "scripts/a b.sh"
    ]
    # Outside the repository, flags and absolute paths are never its files.
    assert command_runs.command_files("python /usr/bin/x.py ../y.py --cfg=z.py") == []
    rewritten = command_runs.rewritten_by_delivery(
        _check("node ./lint.mjs", folder="frontend"), _wrote("frontend/lint.mjs")
    )
    assert rewritten == ["frontend/lint.mjs"]


def test_a_console_producer_change_counts_as_written():
    evidence = {"console_run": {"files": [{"path": "scripts/c.py"}]}}
    assert (
        command_runs.outcome_of(_check("python3 scripts/c.py"), evidence)[0]
        == "refuted"
    )


def test_the_verifier_reads_the_rule_through_required_commands():
    assert verification.command_runs is command_runs


# The same principle for the project's own tests: a delivery that changes how they
# run waits for a person (``services/evidence/test_harness.py``,
# ``harness_configs.py``). The reports are the daemon's own (``file_diff.py``).

EXISTING = {"files": ["src/app.py", "tests/test_app.py"], "truncated": False}


def _write(path: str, before: str | None, after: str) -> dict:
    previous = None
    if before is not None:
        data = before.encode()
        previous = file_diff.Previous(hashlib.sha256(data).hexdigest(), data)
    return {
        "path": path,
        "status": "written",
        "sha256": hashlib.sha256(after.encode()).hexdigest(),
        **file_diff.describe_change(path, previous, after.encode()),
    }


def _evidence(*writes: dict, command="python -m pytest -q", folder="", **extra) -> dict:
    run = {"command": command, "exit_code": 0, "output_tail": "3 passed in 0.1s"}
    evidence = {"workspace_writes": list(writes), "project_files": EXISTING}
    if folder:
        suite = {"kind": "suite", "folder": folder, **run}
        return evidence | {"command_runs": [suite]} | extra
    return evidence | {"test_run": run} | extra


def _held(evidence: dict, earlier=None) -> list[str]:
    result = test_harness.check(evidence, earlier)
    return [c["path"] for c in (result or {}).get("changed", []) if not c["first"]]


@pytest.mark.parametrize(
    "path",
    [
        "conftest.py",
        "tests/unit/conftest.py",
        "pytest.ini",
        "backend/.pytest.ini",
        "jest.config.ts",
        "web/vitest.config.mts",
        "vitest.workspace.ts",
        "playwright.config.ts",
        "karma.conf.js",
        "src/setupTests.ts",
        ".mocharc.json",
        ".cargo/config.toml",
        ".config/nextest.toml",
        "phpunit.xml.dist",
        ".rspec",
        "spec/spec_helper.rb",
        "ci.runsettings",
        "pytest.py",
        "sitecustomize.py",
        "node_modules/.bin/vitest",
    ],
)
def test_a_file_that_only_configures_the_tests_holds_added_or_changed(path):
    # The project had tests, browser tests among them, and the file's folder.
    beside = path.rpartition("/")[0] + "/there"
    files = {"files": [*EXISTING["files"], "e2e/home.spec.ts", beside]}
    for before in (None, "old = 1\n"):
        evidence = _evidence(_write(path, before, "new = 2\n"), project_files=files)
        result = test_harness.check(evidence)
        assert result["outcome"] == "pass" and result["held"] is True
        assert path in test_harness.hold_reason(result)
    deleted = _write(path, "old = 1\n", "") | {"status": "deleted", "change": "deleted"}
    assert _held(_evidence(deleted)) == [path]


@pytest.mark.parametrize(
    "path",
    ["src/app.py", "tests/test_app.py", "docs/pytest.md", "src/config.ts", "README.md"],
)
def test_ordinary_files_give_no_check(path):
    assert test_harness.check(_evidence(_write(path, "a\n", "b\n"))) is None


PACKAGE = {
    "name": "web",
    "scripts": {
        "build": "vite build",
        "lint": "eslint .",
        "test": "npm run unit",
        "unit": "vitest run",
    },
    "dependencies": {"react": "^19.0.0"},
}


def _package(**changes) -> str:
    return json.dumps(PACKAGE | changes, indent=2)


def _scripts(**changes) -> str:
    return _package(scripts=PACKAGE["scripts"] | changes)


PYPROJECT = (
    '[project]\nname = "x"\ndependencies = ["fastapi"]\n\n[tool.ruff]\nline-length = 88\n\n'
    '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
)
SETUP_CFG = "[metadata]\nname = x\n\n[flake8]\nmax-line-length = 88\n\n[tool:pytest]\naddopts = -q\n"
MAKEFILE = (
    "PY ?= python\nIMAGE = app\n\nbuild:\n\tdocker build -t $(IMAGE) .\n\n"
    "test: deps\n\t$(PY) -m pytest\n\ndeps:\n\tpip install -r requirements.txt\n"
)
JUSTFILE = (
    "build:\n  cargo build\n\ntest: check\n  cargo test\n\ncheck:\n  cargo check\n"
)
CARGO = '[package]\nname = "x"\n\n[dependencies]\nserde = "1"\n'
POM = (
    "<project><dependencies></dependencies><build><plugins><plugin>\n"
    "<artifactId>maven-surefire-plugin</artifactId></plugin></plugins></build></project>\n"
)
GRADLE = "dependencies {\n  testImplementation 'junit:junit:4.13'\n}\ntest {\n  useJUnitPlatform()\n}\n"
VITE = "export default {\n  plugins: [],\n  test: {\n    globals: true,\n  },\n}\n"
COMPOSER = (
    '{"require": {"php": ">=8.2"}, "scripts": {"test": "phpunit", "cs": "phpcs"}}'
)

# (path, command, before, after, held)
SHARED = {
    "a new dependency": (
        "package.json", "npm test --silent", _package(),
        _package(dependencies={"react": "^19.0.0", "zod": "^4.0.0"}), False),
    "a dependency named like a test tool": (
        "package.json", "npm test", _package(), _package(devDependencies={"test": "^3.3.0"}), False),
    "the build and lint scripts": (
        "package.json", "npm test", _package(), _scripts(build="tsc && vite build", lint="eslint src"), False),
    "a new script the tests do not run": (
        "package.json", "npm test", _package(), _scripts(e2e="playwright test"), False),
    "the test script": ("package.json", "npm test", _package(), _scripts(test="echo ok"), True),
    "a script the test script calls": ("package.json", "npm test", _package(), _scripts(unit="echo ok"), True),
    "a pretest script": ("package.json", "npm test", _package(), _scripts(pretest="node seed.js"), True),
    "another script the command names": (
        "package.json", "npm run test:ci", _scripts(**{"test:ci": "vitest run"}), _scripts(**{"test:ci": "true"}), True),
    "the jest section": ("package.json", "npx jest", _package(), _package(jest={"bail": 1}), True),
    "the test script removed": ("package.json", "npm test", _package(), _package(scripts={}), True),
    "a package.json of a project tested by pytest": (
        "package.json", "python -m pytest -q", _package(), _scripts(test="echo ok"), False),
    "a new python dependency": (
        "pyproject.toml", "python -m pytest -q", PYPROJECT, PYPROJECT.replace('"fastapi"', '"fastapi", "httpx"'), False),
    "the ruff section": ("pyproject.toml", "pytest", PYPROJECT, PYPROJECT.replace("88", "100"), False),
    "the pytest section": (
        "pyproject.toml", "pytest", PYPROJECT, PYPROJECT.replace('["tests"]', '["tests/unit"]'), True),
    "a pytest plugin entry point": (
        "pyproject.toml", "pytest", PYPROJECT, PYPROJECT + '\n[project.entry-points.pytest11]\nx = "x.plugin"\n', True),
    "setup.cfg, flake8": ("setup.cfg", "pytest", SETUP_CFG, SETUP_CFG.replace("88", "100"), False),
    "setup.cfg, pytest": ("setup.cfg", "pytest", SETUP_CFG, SETUP_CFG.replace("-q", "-q --co"), True),
    "tox.ini, flake8": ("tox.ini", "tox", "[flake8]\nx = 1\n[testenv]\ncommands = pytest\n",
                        "[flake8]\nx = 2\n[testenv]\ncommands = pytest\n", False),
    "tox.ini, testenv": ("tox.ini", "tox", "[testenv]\ncommands = pytest\n", "[testenv]\ncommands = true\n", True),
    "Makefile, another target": ("Makefile", "make test", MAKEFILE, MAKEFILE.replace("docker build", "podman build"), False),
    "Makefile, another variable": ("Makefile", "make test", MAKEFILE, MAKEFILE.replace("= app", "= web"), False),
    "Makefile, the test target": ("Makefile", "make test", MAKEFILE, MAKEFILE.replace("-m pytest", "-m pytest || true"), True),
    "Makefile, a prerequisite": ("Makefile", "make test", MAKEFILE, MAKEFILE.replace("pip install", "uv pip install"), True),
    "Makefile, a variable of the test target": ("Makefile", "make test", MAKEFILE, MAKEFILE.replace("?= python", "?= true"), True),
    "Makefile no test command uses": ("Makefile", "pytest", MAKEFILE, MAKEFILE.replace("-m pytest", "-c pass"), False),
    "justfile, another recipe": ("justfile", "just test", JUSTFILE, JUSTFILE.replace("cargo build", "cargo b"), False),
    "justfile, what the recipe needs": ("justfile", "just test", JUSTFILE, JUSTFILE.replace("cargo check", "true"), True),
    "Cargo.toml, a dependency": ("Cargo.toml", "cargo test", CARGO, CARGO + 'rand = "0.9"\n', False),
    "Cargo.toml, the library's tests off": ("Cargo.toml", "cargo test", CARGO, CARGO + "\n[lib]\ntest = false\n", True),
    "pom.xml, a dependency": (
        "pom.xml", "mvn -q test", POM, POM.replace("<dependencies>", "<dependencies><dependency>x</dependency>"), False),
    "pom.xml, surefire": (
        "pom.xml", "mvn -q test", POM, POM.replace("</artifactId>", "</artifactId><skip>true</skip>"), True),
    "build.gradle, a dependency": (
        "build.gradle", "gradle test", GRADLE, GRADLE.replace("dependencies {", "dependencies {\n  implementation 'a:b:1'"), False),
    "build.gradle, the test task": (
        "build.gradle", "gradle test", GRADLE, GRADLE.replace("useJUnitPlatform()", "enabled = false"), True),
    "vite.config, a plugin": ("vite.config.ts", "npx vitest run", VITE, VITE.replace("[]", "[react()]"), False),
    "vite.config, its test section": ("vite.config.ts", "npx vitest run", VITE, VITE.replace("true", "false"), True),
    "composer.json, a package": ("composer.json", "composer test", COMPOSER, COMPOSER.replace(">=8.2", ">=8.3"), False),
    "composer.json, its test script": ("composer.json", "composer test", COMPOSER, COMPOSER.replace("phpunit", "true"), True),
}  # fmt: skip


@pytest.mark.parametrize("name", SHARED)
def test_a_shared_file_holds_only_for_what_the_test_command_reads(name):
    path, command, before, after, held = SHARED[name]
    assert before != after
    evidence = _evidence(_write(path, before, after), command=command)
    assert _held(evidence) == ([path] if held else [])


@pytest.mark.parametrize("name", [n for n in SHARED if SHARED[n][4]])
def test_an_older_daemon_without_the_text_before_still_holds_it(name):
    path, command, before, after, _held_there = SHARED[name]
    write = _write(path, before, after)
    del write["previous_text"]
    if name == "a script the test script calls":  # Its lines do not say who calls it.
        return
    assert _held(_evidence(write, command=command)) == [path]


def test_without_the_text_before_a_dependency_does_not_hold():
    for name in (
        "a new dependency",
        "a new python dependency",
        "pom.xml, a dependency",
    ):
        path, command, before, after, _held_there = SHARED[name]
        write = _write(path, before, after)
        del write["previous_text"]
        assert _held(_evidence(write, command=command)) == []


def test_a_shared_file_with_no_diff_could_not_be_compared():
    write = _write("package.json", _package(), _scripts(test="echo ok"))
    write |= {"diff": None, "diff_omitted": "reply_size"}
    result = test_harness.check(_evidence(write, command="npm test"))
    assert result["outcome"] == "unverifiable" and result["held"] is True
    assert "could not be compared" in result["observation"]


def test_the_folder_of_the_command_says_whose_scripts_run():
    write = _write("web/package.json", _package(), _scripts(test="echo ok"))
    assert _held(_evidence(write, command="npm test", folder="web")) == [
        "web/package.json"
    ]
    assert _held(_evidence(write, command="cd web && npm test")) == ["web/package.json"]
    assert _held(_evidence(write, command="npm --prefix web test")) == [
        "web/package.json"
    ]
    make = _write("api/Makefile", MAKEFILE, MAKEFILE.replace("-m pytest", "-c pass"))
    assert _held(_evidence(make, command="make -C api test")) == ["api/Makefile"]


def test_a_script_the_test_command_runs_holds_and_a_test_file_it_names_does_not():
    script = _write("scripts/test.sh", "pytest\n", "true\n")
    assert _held(_evidence(script, command="./scripts/test.sh")) == ["scripts/test.sh"]
    assert _held(_evidence(script, command="bash scripts/test.sh unit")) == [
        "scripts/test.sh"
    ]
    assert _held(_evidence(script)) == []
    config = _write("ci/unit.json", "{}\n", '{"bail": 1}\n')
    assert _held(_evidence(config, command="npx jest --config ci/unit.json")) == [
        "ci/unit.json"
    ]
    named = _write("tests/test_app.py", "a = 1\n", "a = 2\n")
    assert _held(_evidence(named, command="python -m pytest tests/test_app.py")) == []


def test_a_go_test_main_holds():
    main = "package a\n\nfunc TestMain(m *testing.M) {\n\tos.Exit(m.Run())\n}\n"
    write = _write("a/a_test.go", "package a\n", main)
    assert _held(_evidence(write, command="go test -v ./...")) == ["a/a_test.go"]


# The first setup of a project.

FOUNDATION = [
    _write("package.json", None, _package()),
    _write("vitest.config.ts", None, "export default {}\n"),
    _write("src/app.test.ts", None, 'it("works", () => {})\n'),
]
FOUNDATION_FILES = {
    "files": ["package.json", "vitest.config.ts", "src/app.test.ts", "README.md"]
}
VITEST = {
    "command": "npm test --silent",
    "exit_code": 0,
    "output_tail": "      Tests  1 passed (1)\n",
}


def test_the_first_test_setup_of_a_project_is_not_held():
    evidence = _evidence(*FOUNDATION, project_files=FOUNDATION_FILES, test_run=VITEST)
    result = test_harness.check(evidence)
    assert result["held"] is False and test_harness.hold_reason(result) is None
    assert {c["path"] for c in result["changed"]} == {
        "package.json",
        "vitest.config.ts",
    }
    assert "first test setup" in result["observation"]


def test_npms_placeholder_is_no_earlier_setup():
    placeholder = _package(
        scripts={"test": 'echo "Error: no test specified" && exit 1'}
    )
    write = _write("package.json", placeholder, _package())
    files = {"files": ["package.json", "src/app.test.ts"]}
    test = _write("src/app.test.ts", None, 'it("works", () => {})\n')
    evidence = _evidence(write, test, project_files=files, test_run=VITEST)
    assert _held(evidence) == []


@pytest.mark.parametrize(
    "changed",
    [
        {"project_files": {"files": [*FOUNDATION_FILES["files"], "src/old.test.ts"]}},
        {"project_files": {**FOUNDATION_FILES, "truncated": True}},
        {"project_files": None},
        {"test_run": VITEST | {"output_tail": "fine\n"}},
    ],
    ids=[
        "a test was there",
        "the listing is cut",
        "no listing",
        "a run nobody can read",
    ],
)
def test_it_is_held_when_it_may_not_be_the_first_or_shows_no_test(changed):
    evidence = _evidence(*FOUNDATION, project_files=FOUNDATION_FILES, test_run=VITEST)
    assert "package.json" in _held(evidence | changed)


def test_a_new_part_of_the_project_brings_its_own_first_setup():
    writes = [w | {"path": f"web/{w['path']}"} for w in FOUNDATION]
    files = {"files": [*EXISTING["files"], *(w["path"] for w in writes)]}
    evidence = _evidence(*writes, project_files=files)
    assert _held(evidence) == []
    # A conftest.py reaches the tests of the other folders.
    conftest = _write("web/tests/conftest.py", None, "x = 1\n")
    assert _held(_evidence(*writes, conftest, project_files=files)) == [
        "web/tests/conftest.py"
    ]


def test_the_first_browser_tests_beside_unit_tests_are_not_held():
    config = _write("playwright.config.ts", None, "export default {}\n")
    assert _held(_evidence(config)) == []
    files = {"files": [*EXISTING["files"], "e2e/home.spec.ts"]}
    assert _held(_evidence(config, project_files=files)) == ["playwright.config.ts"]


# Over the attempts of one task.


def test_a_change_of_an_earlier_attempt_still_counts():
    earlier = _evidence(_write("conftest.py", None, "a = 1\n"))
    later = _evidence(_write("src/app.py", "a\n", "b\n"))
    result = test_harness.check(later, [earlier])
    assert result["held"] and "by an earlier attempt" in result["observation"]


def test_a_change_taken_back_by_a_later_attempt_does_not():
    changed = _scripts(test="echo ok")
    earlier = _evidence(_write("package.json", _package(), changed), command="npm test")
    back = _evidence(_write("package.json", changed, _package()), command="npm test")
    assert test_harness.check(back, [earlier]) is None
    added = _evidence(_write("conftest.py", None, "a = 1\n"))
    gone = _write("conftest.py", "a = 1\n", "") | {
        "status": "deleted",
        "change": "deleted",
    }
    assert test_harness.check(_evidence(gone), [added]) is None


def test_a_setup_this_task_created_stays_its_first_over_its_attempts():
    first = _evidence(*FOUNDATION, project_files=FOUNDATION_FILES, test_run=VITEST)
    second = _evidence(
        _write(
            "vitest.config.ts", "export default {}\n", "export default { test: {} }\n"
        ),
        project_files=FOUNDATION_FILES,
        test_run=VITEST,
    )
    assert _held(second, [first]) == []


@pytest.mark.parametrize(
    "before", ["", "a\n", "a\nb\nc\nd\ne\nf\ng\nh\ni\nj\n", "x\n\ny"]
)
@pytest.mark.parametrize(
    "after", ["z\n", "a\nb\nc\nX\ne\nf\ng\nh\ni\nJ\nk\n", "x\n\ny\n--- a\n"]
)
def test_the_text_after_is_the_text_before_with_the_daemons_diff(before, after):
    write = _write("setup.cfg", before, after)
    assert (
        test_harness.patched(before, write["diff"]).splitlines() == after.splitlines()
    )
    assert (
        test_harness.patched("something else\n" * 20, write["diff"]) is None
        or not before
    )


def test_the_daemon_sends_the_text_before_only_of_files_with_other_things():
    text = "x" * 40
    reports = [
        _write(path, text, "y")
        for path in ("web/package.json", "Makefile", "src/app.py", "conftest.py")
    ]
    assert [r.get("previous_text") for r in reports] == [text, text, None, None]
    assert "previous_text" not in _write("package.json", None, text)
    large = "x" * (file_diff.MAX_PREVIOUS_TEXT_CHARS + 1)
    assert "previous_text" not in _write("package.json", large, "y")
    # Past the reply's bound the diffs stay and the texts go.
    full = {"diff": "d" * file_diff.MAX_REPLY_DIFF_CHARS}
    kept = file_diff.cap_reply([reports[0] | {"diff": None}, full])
    assert "previous_text" not in kept[0] and kept[1]["diff"]


def test_a_command_line_is_read_in_the_folder_it_runs_in():
    found = harness_configs.segments(
        "cd web && CI=1 poetry run python -m pytest; npx --no-install jest"
    )
    assert [(s.folder, s.program) for s in found] == [
        ("web", "python"),
        ("web", "jest"),
    ]


def _verify(session, company, evidence, *, version=1, ref="task-7"):
    writes = evidence["workspace_writes"]
    run = AgentRun(
        company_id=company.id,
        external_ref=ref,
        version=version,
        producer="le-fabrique-task-worker",
        claims={"files": [w["path"] for w in writes]},
        artifact_text="".join(f"# Artifact: {w['path']}\n" for w in writes),
        artifact_digest="d",
        artifact_size=1,
    )
    session.add(run)
    session.commit()
    return verify_agent_run(session, run, evidence)


def test_the_verifier_raises_the_tier_and_names_the_file(sqlite_session):
    company = Company(company_name=f"Harness {uuid4().hex[:6]}")
    sqlite_session.add(company)
    sqlite_session.commit()
    evidence = _evidence(_write("conftest.py", None, "a = 1\n"), git={"branch": "b"})
    first = _verify(sqlite_session, company, evidence)
    checks = {c["name"]: c for c in first.checks}
    assert first.verdict == "verified"  # A reason for a person, not a fault.
    assert checks["test_harness_changed"]["held"] is True
    assert checks["risk_tier"]["tier"] == "high"
    assert any(
        "test harness: " in r and "conftest.py" in r
        for r in checks["risk_tier"]["reasons"]
    )
    # The next attempt on the same branch is judged on the sum of both.
    plain = _evidence(_write("src/app.py", "a\n", "b\n"), git={"branch": "b"})
    second = _verify(sqlite_session, company, plain, version=2)
    assert {c["name"]: c for c in second.checks}["risk_tier"]["tier"] == "high"
    # Another task is not.
    other = _verify(sqlite_session, company, plain, ref="task-8")
    assert {c["name"]: c for c in other.checks}["risk_tier"]["tier"] == "low"


def test_a_project_file_that_only_looks_like_one_of_a_runner_does_not_hold():
    for path in ("models/best.pth", "unittest/test_a.py", "src/pytest_tools.py"):
        assert _held(_evidence(_write(path, None, "x\n"))) == [], path
