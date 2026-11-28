"""A delivery's lint and type check, judged on the files it changed (issue #782).

In the #780 rerun task 20 passed QA and the Verifier with ``tsc --noEmit``
failing (TS6133, an unused import in ``TaskDetails.wideScreens.test.tsx``):
the delivery ran only its tests, and Vitest does not check types
(``workspace/stack_profiles``, ``loop/delivery_static``,
``evidence/command_runs``, ``evidence/required_checks``). Real commands in
``tmp_path``, through the same fake daemon as ``test_stack_roots``.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from services.evidence import command_runs, required_checks
from services.loop import delivery_static
from services.workspace import stack_profiles, stack_roots
from test_stack_roots import (  # noqa: F401 - _clean_env is an autouse fixture
    PY,
    _clean_env,
    _ctx,
    _executed,
    _files,
)
from test_stack_roots import _deliver as _tests_and_suites

_PRINTED: list[str] = []
_OUT: list[Path] = []


@pytest.fixture(autouse=True)
def _printed_in(tmp_path_factory):
    _OUT[:] = [tmp_path_factory.mktemp("printed")]


TS6133 = (
    "src/pages/TaskDetails.wideScreens.test.tsx(6,1): error TS6133: "
    "'useTaskCost' is declared but its value is never read."
)


async def _deliver(ctx):
    from services.loop import delivery_static

    await _tests_and_suites(ctx)
    await delivery_static.run(ctx)


def _prints(text: str, code: int) -> str:
    """A command that prints *text* and exits *code* (the text kept in a
    file, so quotes in it never meet the shell)."""
    _PRINTED.append(text)
    path = _OUT[0] / f"out{len(_PRINTED)}.txt"
    path.write_text(text + "\n")
    return f"{PY} -c \"import sys; print(open(r'{path}').read(), end=''); sys.exit({code})\""


def _web(tmp_path, **commands):
    _files(tmp_path, {"web/x.txt": ""})
    return {"test": "", "folders": {"web": {"test": "", **commands}}}


def _static(evidence):
    return [r for r in evidence.get("command_runs") or [] if r["kind"] == "static"]


# --- detection ------------------------------------------------------------------


def test_a_typescript_project_is_type_checked_by_its_script_or_by_tsc(tmp_path):
    plain = _files(tmp_path / "a", {"package.json": "{}", "tsconfig.json": "{}"})
    assert (
        stack_profiles.detect(str(plain))["typecheck"]
        == "npx --no-install tsc --noEmit"
    )
    scripted = _files(
        tmp_path / "b",
        {
            "package.json": json.dumps({"scripts": {"typecheck": "tsc -b"}}),
            "tsconfig.json": "{}",
        },
    )
    assert stack_profiles.detect(str(scripted))["typecheck"] == (
        "npm run typecheck --silent"
    )
    javascript = _files(tmp_path / "c", {"package.json": "{}"})
    assert stack_profiles.detect(str(javascript))["typecheck"] is None


def test_a_python_project_is_type_checked_only_when_it_configures_mypy(tmp_path):
    poetry = "[tool.poetry]\nname='b'\n"
    typed = _files(tmp_path / "a", {"pyproject.toml": poetry + "[tool.mypy]\n"})
    assert stack_profiles.detect(str(typed))["typecheck"] == (
        "poetry run python -m mypy ."
    )
    untyped = _files(tmp_path / "b", {"pyproject.toml": poetry})
    assert stack_profiles.detect(str(untyped))["typecheck"] is None


def test_a_folder_carries_its_lint_and_type_check_and_a_company_may_turn_one_off():
    detected = {
        "web": {
            "stack": "node",
            "test": "npm test",
            "lint": "npm run lint --if-present",
            "lint_script": "eslint src",
            "typecheck": "npx --no-install tsc --noEmit",
        }
    }
    named = {"folders": {"web": {"typecheck": ""}}}
    (web,) = stack_roots.resolve_folders(None, detected, named)
    assert web["lint"] == "npm run lint --if-present"
    assert web["lint_script"] == "eslint src"
    assert web["typecheck"] is None


# --- the delivery's runs ----------------------------------------------------------


def test_a_type_error_in_a_file_the_delivery_wrote_refutes_it_with_the_line(tmp_path):
    overrides = _web(tmp_path, typecheck=_prints(TS6133, 2))
    ctx, _daemon, evidence = _ctx(
        tmp_path, overrides, writes=["web/src/pages/TaskDetails.wideScreens.test.tsx"]
    )
    asyncio.run(_deliver(ctx))
    (record,) = _static(evidence)
    assert record["check"] == "typecheck" and record["folder"] == "web"
    assert record["errors_in"] == ["src/pages/TaskDetails.wideScreens.test.tsx"]
    check = command_runs.check(evidence)
    assert check["outcome"] == "refuted"
    assert "TS6133" in check["observation"]
    assert "files this delivery changed" in check["observation"]
    assert evidence["static_expected"] == [{"folder": "web", "check": "typecheck"}]


def test_errors_only_in_files_the_delivery_did_not_touch_are_not_its_own(tmp_path):
    other = "src/old.ts(1,1): error TS2304: Cannot find name 'x'."
    overrides = _web(tmp_path, lint=_prints("ok", 0), typecheck=_prints(other, 2))
    ctx, _daemon, evidence = _ctx(tmp_path, overrides, writes=["web/src/new.ts"])
    asyncio.run(_deliver(ctx))
    assert [r["check"] for r in _static(evidence)] == ["lint", "typecheck"]
    outcome, text = command_runs.outcome_of(_static(evidence)[1], evidence)
    assert outcome == "pass" and "did not change" in text
    assert command_runs.check(evidence)["outcome"] == "pass"


def test_a_failure_that_names_no_source_file_is_unverifiable(tmp_path):
    broken = "error TS5058: The specified path does not exist: 'tsconfig.json'."
    overrides = _web(tmp_path, typecheck=_prints(broken, 1))
    ctx, _daemon, evidence = _ctx(tmp_path, overrides, writes=["web/src/new.ts"])
    asyncio.run(_deliver(ctx))
    assert command_runs.check(evidence)["outcome"] == "unverifiable"


def test_a_lint_that_rewrites_files_is_not_run(tmp_path):
    overrides = _web(tmp_path, lint="eslint --fix src")
    ctx, daemon, evidence = _ctx(tmp_path, overrides, writes=["web/src/new.ts"])
    asyncio.run(_deliver(ctx))
    assert not any("eslint" in c for c in _executed(daemon))
    (record,) = _static(evidence)
    assert record["refused"] and "rewrite" in record["reason"]
    assert command_runs.check(evidence)["outcome"] == "unverifiable"


def test_the_root_s_checks_run_for_a_file_in_no_folder(tmp_path):
    overrides = {"test": "", "lint": _prints("app.py:3:1: F401 unused", 1)}
    ctx, _daemon, evidence = _ctx(tmp_path, overrides, writes=["app.py"])
    asyncio.run(_deliver(ctx))
    (record,) = _static(evidence)
    assert record["folder"] == "" and record["errors_in"] == ["app.py"]
    assert command_runs.check(evidence)["outcome"] == "refuted"


def test_without_a_report_of_what_changed_nothing_static_runs(tmp_path):
    overrides = _web(tmp_path, typecheck=_prints(TS6133, 2))
    ctx, _daemon, evidence = _ctx(tmp_path, overrides)
    asyncio.run(_deliver(ctx))
    assert _static(evidence) == [] and "static_expected" not in evidence


# --- reading the output ------------------------------------------------------------


def test_the_files_are_found_in_absolute_relative_and_windows_paths():
    eslint = "/work/web/src/a.ts\n  6:1  error  'x' is unused  no-unused-vars\n"
    assert command_runs.static_reading(eslint, ["src/a.ts"])["errors_in"] == [
        "src/a.ts"
    ]
    windows = "C:\\work\\web\\src\\a.ts(6,1): error TS6133"
    assert command_runs.static_reading(windows, ["src/a.ts"])["errors_in"] == [
        "src/a.ts"
    ]
    # A longer name that ends the same way is another file.
    other = "src/data.ts(1,1): error TS6133"
    reading = command_runs.static_reading(other, ["src/a.ts", "a.ts"])
    assert reading["errors_in"] == [] and reading["names_files"]


# --- what was required -------------------------------------------------------------


def test_an_expected_static_check_that_never_ran_is_unverifiable():
    evidence = {
        "static_expected": [
            {"folder": "web", "check": "lint"},
            {"folder": "web", "check": "typecheck"},
        ],
        "command_runs": [
            {"kind": "static", "folder": "web", "check": "lint", "exit_code": 0}
        ],
        "test_run": {"command": "npm test", "exit_code": 0},
    }
    checks = [{"name": "tests_run", "outcome": "pass"}]
    (missing,) = required_checks.missing(["web/src/a.ts"], evidence, checks)
    assert missing["name"] == required_checks.STATIC_CHECKS
    assert missing["outcome"] == "unverifiable"
    assert "typecheck in web/" in missing["observation"]
    policy = required_checks.policy(["web/src/a.ts"], evidence)
    assert policy == {"version": "v2", "required": ["tests_run", "static_checks"]}
    # Documentation alone requires nothing, static or not.
    assert required_checks.missing(["README.md"], evidence, checks) == []


def test_only_the_checks_the_project_declares_run_not_the_stack_s_defaults(tmp_path):
    """A Python project without ruff configured: its stack's default lint
    (``python -m ruff check .``) may not be installed in the sandbox."""
    bare = _files(tmp_path / "a", {"requirements.txt": "requests\n"})
    profile = stack_profiles.detect(str(bare))
    assert profile["lint"] and profile["declared"] == []
    configured = _files(
        tmp_path / "b", {"pyproject.toml": "[project]\nname='b'\n[tool.ruff]\n"}
    )
    assert stack_profiles.detect(str(configured))["declared"] == ["lint"]
    typescript = _files(
        tmp_path / "c",
        {
            "package.json": json.dumps({"scripts": {"lint": "eslint src"}}),
            "tsconfig.json": "{}",
        },
    )
    assert sorted(stack_profiles.detect(str(typescript))["declared"]) == [
        "lint",
        "typecheck",
    ]
    default = {"lint": "python -m ruff check .", "source": {"lint": "detected"}}
    assert not delivery_static.runs(default, "lint")
    assert delivery_static.runs({**default, "declared": ["lint"]}, "lint")
    assert delivery_static.runs({**default, "source": {"lint": "company"}}, "lint")
