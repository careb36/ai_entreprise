"""The merged tree's type check and lint beside the same checks at the base (issue #781, point 4).

The integration judges the folders' ``lint`` and ``typecheck`` on the files
the sprint changed (``integration_checks``, reviewdog's
``-filter-mode=file``): an error in one of them fails the check. An error in
a file the sprint did not change can still be the sprint's (a function
renamed in a changed file and still called from an untouched one), or one the
base already had. Telling them apart needs the same check run at the base.

When a static check at the integrated commit exited with errors only in other
files, the same command runs, in the same folder and sandbox, in the detached
worktree the daemon made at the base (``base_worktree``, at ``base_commit``,
the commit ``changed_files`` is listed against; ``workspace.git.integrate``
with ``baseline``). Each output is read by the backend from the bytes the
daemon sent, never from an agent's report: every line that names a source
file becomes a key with its line and column numbers and the worktree's own
path left out (an ESLint "stylish" line takes the file of the heading above
it). An error at the integrated commit whose key the base's output does not
hold, as many times, is new; a new error in a file the sprint did not change
fails the check (``new_errors``). The base run is kept on the merged run's
record (``baseline``: the commit, the command, its exit status, the sha256 of
its output, the outcome and up to ``MAX_NEW`` new lines). When the base could
not be checked (no sandbox, the tool missing there, an output that names no
file), the outcome is ``unverifiable`` and the merged run is judged as
before: the errors elsewhere are only noted.

Reference: the baseline mode of linters and type checkers (ESLint's
suppressions file, mypy and Pyright baselines, Danger's and reviewdog's
"new issues only"): compare against the base, judge only what is new. Design
only, no code.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from services.evidence import command_runs
from services.workspace import delivery_commands
from services.workspace.project_profile import Context

STATIC = "static"
MAX_NEW = 20
NEW_ERRORS, NO_NEW_ERRORS, UNVERIFIABLE = "new_errors", "no_new_errors", "unverifiable"
# A source file, as ``command_runs`` names one in a check's output.
_SOURCE = re.compile(
    r"[\w./\\-]+\.(?:[cm]?[jt]sx?|py|pyi|go|rs|rb|php|java|kt|cs|vue|svelte)\b"
)
# Line and column numbers: ``a.ts(10,5)``, ``a.py:10:5``, ``  10:5  error``.
_POSITION = re.compile(r"\(\d+(?:,\d+)*\)|:\d+(?::\d+)*(?=[:\s]|$)|^\s*\d+:\d+")
_STYLISH = re.compile(r"^\s+\d+:\d+\s")


def _strip_root(output: str, root: str | None) -> str:
    if not root:
        return output
    root = root.rstrip("/\\")
    for form in {root, root.replace("/", "\\")}:
        output = output.replace(form + "/", "").replace(form + "\\", "")
    return output


def error_keys(output: str, root: str | None = None) -> list[tuple[str, str]]:
    """``(key, line)`` for each line of *output* that names a source file.

    The key leaves out line and column numbers and *root*, the worktree the
    check ran in, so the same error reads the same at the base and at the
    integrated commit even when lines moved."""
    found: list[tuple[str, str]] = []
    current = ""
    for raw in _strip_root(output or "", root).splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        bare = " ".join(_POSITION.sub("", line).split())
        if _STYLISH.match(line) and current:
            key = f"{current} {bare}"
        elif _SOURCE.fullmatch(line.strip()):
            current = line.strip()  # An ESLint "stylish" heading: the file below.
            continue
        else:
            key = bare
        if _SOURCE.search(key):
            found.append((key, line.strip()[:300]))
    return found


def new_errors(
    merged: str,
    base: str,
    judged: list[str],
    merged_root: str | None = None,
    base_root: str | None = None,
) -> list[str]:
    """The lines of *merged* whose error *base* did not have, in files not in *judged*."""
    left = Counter(key for key, _line in error_keys(base, base_root))
    out = []
    for key, line in error_keys(merged, merged_root):
        if left[key] > 0:
            left[key] -= 1
        elif not any(path and path in key for path in judged):
            out.append(line)
    return out


def worth_comparing(record: dict[str, Any]) -> bool:
    """A static run at the integrated commit that exited with errors only in
    files the sprint did not change: the base decides whether they are new."""
    code = record.get("exit_code")
    return (
        record.get("kind") == STATIC
        and not record.get("refused")
        and isinstance(code, int)
        and not isinstance(code, bool)
        and code != 0
        and command_runs.outcome_of(record)[0] == "pass"
    )


def judge(
    record: dict[str, Any],
    base_record: dict[str, Any],
    merged_output: str,
    base_output: str,
    roots: tuple[str | None, str | None],
    base_commit: str | None,
) -> dict[str, Any]:
    """What the base run says of *record*'s errors elsewhere; pure."""
    kept = {
        "commit": base_commit,
        "command": base_record.get("command"),
        "exit_code": base_record.get("exit_code"),
        "output_sha256": base_record.get("output_sha256"),
    }
    code = base_record.get("exit_code")
    if (
        not isinstance(code, int)
        or isinstance(code, bool)
        or base_record.get("timed_out")
    ):
        why = base_record.get("reason") or "it did not finish"
        return {**kept, "outcome": UNVERIFIABLE, "reason": str(why)[:300]}
    if command_runs.unavailable(base_record):
        return {
            **kept,
            "outcome": UNVERIFIABLE,
            "reason": "the tool is not there at the base",
        }
    if code != 0 and not _SOURCE.search(base_output or ""):
        return {
            **kept,
            "outcome": UNVERIFIABLE,
            "reason": "at the base it exited without naming a source file",
        }
    lines = new_errors(
        merged_output, base_output, record.get("judged_files") or [], *roots
    )
    if not lines:
        return {**kept, "outcome": NO_NEW_ERRORS, "new_count": 0}
    return {
        **kept,
        "outcome": NEW_ERRORS,
        "new_count": len(lines),
        "new_errors": lines[:MAX_NEW],
    }


async def run(
    nats_client: Any,
    engine: Any,
    sprint: dict[str, Any],
    reply: dict[str, Any],
    records: list[dict[str, Any]],
    outputs: dict[tuple[str, str], str],
) -> None:
    """Run at the base each static check worth comparing; its ``baseline`` goes on the record.

    *sprint* is ``{"id", "company_id"}``; *reply* the daemon's integration
    reply (``base_worktree``, ``base_commit``, ``test_worktree``); *outputs*
    the merged runs' outputs by ``(folder, check)``."""
    todo = [
        r
        for r in records
        if worth_comparing(r) and (r.get("folder") or "", r.get("check")) in outputs
    ]
    base_root = reply.get("base_worktree")
    if not todo:
        return
    if not base_root:
        for record in todo:
            record["baseline"] = {
                "outcome": UNVERIFIABLE,
                "reason": "the daemon made no worktree at the base (an older daemon)",
            }
        return
    ctx = Context(nats_client, sprint, {"workspace_root": base_root}, engine)
    await ctx.read_first()
    await delivery_commands.prepare_stack_image(ctx)
    await delivery_commands.install_dependencies(ctx)
    box, unavailable = await delivery_commands.sandbox_box(ctx)
    for record in todo:
        folder = record.get("folder") or ""
        base_record, base_output = await delivery_commands.run_in_folder(
            ctx, STATIC, folder or None, record["command"], box, unavailable
        )
        record["baseline"] = judge(
            record,
            base_record,
            outputs[(folder, record.get("check"))],
            base_output,
            (reply.get("test_worktree"), base_root),
            reply.get("base_commit"),
        )


def failed(record: dict[str, Any]) -> bool:
    """Whether the base run found a new error in a file the sprint did not change."""
    return (record.get("baseline") or {}).get("outcome") == NEW_ERRORS


def sentence(record: dict[str, Any]) -> str | None:
    """What the base run adds to the record's observation, or ``None``."""
    baseline = record.get("baseline")
    if not isinstance(baseline, dict):
        return None
    at = f" at the base {str(baseline.get('commit') or '')[:7]}".rstrip()
    outcome = baseline.get("outcome")
    if outcome == NEW_ERRORS:
        shown = "; ".join(baseline.get("new_errors") or [])[:600]
        return (
            f"{baseline.get('new_count')} error(s) in files the sprint did not "
            f"change that the same check{at} did not have: {shown}"
        )
    if outcome == NO_NEW_ERRORS:
        return f"the same check{at} had the same errors: none is new"
    return f"the base could not be checked: {baseline.get('reason') or 'unknown'}"


__all__ = [
    "MAX_NEW",
    "error_keys",
    "failed",
    "judge",
    "new_errors",
    "run",
    "sentence",
    "worth_comparing",
]
