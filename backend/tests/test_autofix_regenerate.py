"""The platform's autofix regenerates the protected-path list (issue #782).

Sprint 6's task 22 spent its three reworks on bookkeeping: a new test that
imports the evidence must be in ``protected_list.json`` and
``.github/CODEOWNERS``. ``scripts/protected_paths_data.py`` now adds the
CODEOWNERS lines too and, with ``--grow-only``, writes nothing when
protection would shrink; a company's ``autofix_commands`` run it in the
delivery's autofix (``workspace/stack_roots``, ``loop/delivery_autofix``).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest
from services.loop import delivery_autofix
from services.workspace import stack_roots
from test_delivery_autofix import _announced, _ctx, _Stub  # noqa: F401 - fixture

REPO = Path(__file__).resolve().parents[2]
REGENERATE = "python3 scripts/protected_paths_data.py --grow-only"
GENERATED = [
    "backend/app/services/evidence/protected_list.json",
    ".github/CODEOWNERS",
]


def _script():
    path = REPO / "scripts" / "protected_paths_data.py"
    spec = importlib.util.spec_from_file_location("protected_paths_data_t", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CODEOWNERS = (
    "*  @someone\n"
    "/bench/  @owner\n"
    "/backend/tests/test_a.py                        @owner\n"
    "/backend/tests/test_c.py                        @owner\n"
    "/docs/  @docs\n"
)


def test_a_protected_file_with_no_codeowners_line_gets_one_in_order():
    script = _script()
    patterns = [
        "bench/**",
        "backend/tests/test_a.py",
        "backend/tests/test_b.py",
        "backend/tests/test_*_x.py",
    ]
    text = script.codeowners_with(patterns, CODEOWNERS)
    lines = text.splitlines()
    assert lines[3] == f"{'/backend/tests/test_b.py':<48} @owner"
    assert lines[2].startswith("/backend/tests/test_a.py") and lines[4].startswith(
        "/backend/tests/test_c.py"
    )
    # Every other line is kept; a wildcard is a person's to add.
    assert [line for line in lines if line != lines[3]] == CODEOWNERS.splitlines()
    assert script.codeowners_with(patterns[:2], CODEOWNERS) == CODEOWNERS


def _generator(tmp_path, monkeypatch, current: list[str], new: list[str]):
    script = _script()
    out = tmp_path / "protected_list.json"
    out.write_text(json.dumps({"patterns": current}))
    owners = tmp_path / "CODEOWNERS"
    owners.write_text(CODEOWNERS)
    monkeypatch.setattr(script, "OUT", out)
    monkeypatch.setattr(script, "CODEOWNERS", owners)
    monkeypatch.setattr(script, "REPO", tmp_path)
    monkeypatch.setattr(
        script, "render", lambda: json.dumps({"patterns": new}, indent=2) + "\n"
    )
    return script, out, owners


def test_grow_only_writes_a_list_that_only_grows_and_its_codeowners_line(
    tmp_path, monkeypatch
):
    script, out, owners = _generator(
        tmp_path,
        monkeypatch,
        ["backend/tests/test_a.py"],
        ["backend/tests/test_a.py", "backend/tests/test_b.py"],
    )
    monkeypatch.setattr("sys.argv", ["x", "--grow-only"])
    assert script.main() == 0
    assert json.loads(out.read_text())["patterns"][-1] == "backend/tests/test_b.py"
    assert "/backend/tests/test_b.py" in owners.read_text()


def test_grow_only_writes_nothing_when_protection_would_shrink(
    tmp_path, monkeypatch, capsys
):
    script, out, owners = _generator(
        tmp_path,
        monkeypatch,
        ["backend/tests/test_a.py", "backend/tests/test_gone.py"],
        ["backend/tests/test_a.py", "backend/tests/test_b.py"],
    )
    before = out.read_text()
    monkeypatch.setattr("sys.argv", ["x", "--grow-only"])
    assert script.main() == script.SHRANK
    assert out.read_text() == before and owners.read_text() == CODEOWNERS
    assert "backend/tests/test_gone.py" in capsys.readouterr().out


def test_the_repository_s_list_and_codeowners_are_what_the_script_writes():
    script = _script()
    patterns = json.loads(script.render())["patterns"]
    owned = (REPO / ".github" / "CODEOWNERS").read_text(encoding="utf-8")
    assert script.codeowners_with(patterns, owned) == owned


# --- the company's autofix commands -----------------------------------------------


def test_a_company_names_commands_and_the_files_they_regenerate():
    raw = {"autofix_commands": [{"command": REGENERATE, "files": GENERATED}]}
    assert stack_roots.validate_overrides(raw)["autofix_commands"] == [
        {"command": REGENERATE, "files": GENERATED}
    ]
    for bad in (
        [{"command": REGENERATE}],
        [{"command": REGENERATE, "files": ["../outside"]}],
        [{"command": REGENERATE, "files": [".git/config"]}],
        [{"command": REGENERATE, "files": ["/etc/passwd"]}],
        [{"command": REGENERATE, "files": GENERATED, "folder": "x"}],
    ):
        with pytest.raises(ValueError):
            stack_roots.validate_overrides({"autofix_commands": bad})


def _regenerating(daemon, writes):
    ctx, evidence = _ctx(daemon, writes, folders=[])
    ctx._company["overrides"] = {
        "autofix_commands": [{"command": REGENERATE, "files": GENERATED}]
    }
    return ctx, evidence


def test_the_regenerated_files_go_in_the_platform_s_commit():
    daemon = _Stub(
        before={GENERATED[0]: "1", GENERATED[1]: "2"},
        after={GENERATED[0]: "1b", GENERATED[1]: "2b"},
    )
    ctx, evidence = _regenerating(daemon, ["backend/tests/test_file_shrink.py"])
    asyncio.run(delivery_autofix.run(ctx))
    run = [p for s, p in daemon.requests if s == "workspace.execute"]
    assert [p["command"] for p in run] == [REGENERATE]
    commit = next(p for s, p in daemon.requests if s == "workspace.git.commit")
    assert commit["paths"] == GENERATED
    assert f"Regenerated by: {REGENERATE}" in commit["message"]
    assert evidence["autofix"]["fixed"] == GENERATED


def test_a_delivery_of_prose_regenerates_nothing():
    daemon = _Stub(before={}, after={})
    ctx, evidence = _regenerating(daemon, ["docs/contexts/evidence.md"])
    asyncio.run(delivery_autofix.run(ctx))
    assert daemon.requests == [] and "autofix" not in evidence
