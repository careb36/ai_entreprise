"""Do a delivery's acceptance tests notice when its code is broken (issue #981)?

After an implementation task's tests passed, and only with
``DELIVERY_PLANTED_FAULTS`` above 0, the daemon plants that many small faults
in the lines the delivery wrote and runs the tests of the task's criteria
against each (``workspace.faults``, ``vscode-daemon/planted_faults.py``). The
lines come from the diffs the daemon computed for its own writes, never from
the agent. ``evidence["planted_faults"]`` keeps the reply; the Verifier reads
it (``evidence/planted_faults``).

Only Python, only a single pytest command at the project's root, and only in
a sandbox. Anything else is recorded with its reason: not measured is never
read as "the tests are good".

Mutation testing (DeMillo, Lipton and Sayward, 1978). The occasion was the
skill of anthropics/rattle (Apache-2.0), which ends with "planting bugs" to
see each proof fail; no code is copied.
"""

from __future__ import annotations

import re
from typing import Any

from config import settings

from services.evidence import criteria_tests
from services.tools import test_commands
from services.workspace import delivery_commands
from services.workspace.project_profile import Context

MAX_FAULTS = 20
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def written_lines(diff: str) -> list[list[int]]:
    """The lines of the new file a unified *diff* adds, as inclusive ranges."""
    found: list[list[int]] = []
    row = 0
    for line in diff.split("\n"):
        if start := _HUNK.match(line):
            row = int(start.group(1))
        elif row and line.startswith("+"):
            if found and found[-1][1] == row - 1:
                found[-1][1] = row
            else:
                found.append([row, row])
            row += 1
        elif row and line.startswith(" "):
            row += 1
    return found


def targets(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    """The Python files the daemon saw the delivery write, tests aside, with
    the lines it wrote and the sha256 it read back."""
    found = []
    for write in evidence.get("workspace_writes") or []:
        if not isinstance(write, dict) or write.get("status") != "written":
            continue
        path, diff, sha = write.get("path"), write.get("diff"), write.get("sha256")
        if not (isinstance(path, str) and isinstance(diff, str) and sha):
            continue
        if not path.endswith(".py") or criteria_tests.is_test_file(path):
            continue
        if path.rsplit("/", 1)[-1] != "conftest.py" and (lines := written_lines(diff)):
            found.append({"path": path, "sha256": sha, "lines": lines})
    return found


def command_for(command: str, criteria: list[str]) -> str | None:
    """The pytest *command* narrowed to the tests named after *criteria*, or
    ``None`` when it is not one plain pytest run."""
    _env, plain = test_commands.split_env(command.strip())
    if any(c in plain for c in test_commands.SHELL_OPERATORS):
        return None
    wrapper = next((w for w in test_commands.WRAPPERS if plain.startswith(w)), "")
    inner = plain[len(wrapper) :]
    if not any(test_commands.runs_with(inner, r) for r in test_commands.PYTEST):
        return None
    names = " or ".join(criteria_tests.token(c) for c in criteria)
    return f'{command.strip()} -x -k "{names}"'


async def run(ctx: Context) -> None:
    """Measure the delivery's acceptance tests, when there is something to
    measure: every criterion of an implementation task passed."""
    wanted = min(max(int(settings.DELIVERY_PLANTED_FAULTS), 0), MAX_FAULTS)
    evidence = ctx.evidence
    acceptance = evidence.get("acceptance") or {}
    tested = acceptance.get("tested") or []
    if (
        not wanted
        or not tested
        or acceptance.get("kind") == criteria_tests.ACCEPTANCE_KIND
    ):
        return
    results = (evidence.get("test_run") or {}).get("criteria") or {}
    if any(results.get(c) != criteria_tests.RESULT_PASS for c in tested):
        return  # The criteria are not met yet: that is the check's to say.
    files = targets(evidence)
    command = command_for(str(evidence["test_run"].get("command") or ""), tested)
    record: dict[str, Any] = {"criteria": tested}
    if not files:
        record["reason"] = "the delivery wrote no Python code"
    elif command is None:
        record["reason"] = "the test command is not a single pytest run"
    else:
        record["command"] = command
        record |= await delivery_commands.plant_faults(
            ctx, {"command": command, "files": files, "max_faults": wanted}
        )
    evidence["planted_faults"] = record
