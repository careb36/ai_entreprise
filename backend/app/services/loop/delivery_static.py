"""A delivery's static checks: the lint and the type check of each folder it wrote in (issue #782).

In the #780 rerun a delivery passed QA and the Verifier with a TypeScript
error (an unused import, TS6133): Vitest strips types without checking them,
and the delivery ran only the tests. Taken from GitHub Copilot cloud agent,
which checks that the build, tests and linter pass before it pushes, and from
reviewdog's ``-filter-mode=file``, which reports a linter's findings only in
the files a change touched (design only, no code).

After the tests (``delivery_suites``), for each place the delivery wrote in,
the stack profile's ``lint`` and ``typecheck`` commands run in the sandbox,
when the company set them or the project's own files declare them (``runs``):

- each folder (``workspace/stack_roots``) that holds a file the daemon saw it write,
  with that folder's commands;
- the root, with the root's commands, when a file is in no folder.

The files are the daemon's report of what it wrote, never the agent's list.
A command that may rewrite files (an autofix flag, a formatter, a lint script
naming one: ``edit_lint.writes_files``) is not run: a check must not change
the delivery it judges, and the record says why. Without a report of what
changed nothing runs here: the files to judge are unknown, and a repository
with old lint errors would fail every check. A sprint's integration passes
*changed*, the files the daemon saw the sprint branch change against its
base (``vscode-daemon/sprint_integration.changed_files``, issue #781 point
4), so the merged tree is judged on the sprint's files the same way.

Each run is kept in ``evidence["command_runs"]`` as kind ``static`` with
``check`` (``lint`` or ``typecheck``) and what its output says about the
delivery's files (``command_runs.static_reading``); the Verifier's
``required_commands`` check judges it. What had to run is recorded first, in
``evidence["static_expected"]``, so ``required_checks`` can tell a check that
never ran from one that was not asked for.
"""

from __future__ import annotations

from typing import Any

from services.evidence import command_runs
from services.tools import edit_lint
from services.workspace import delivery_commands
from services.workspace.project_profile import Context

CHECKS = ("lint", "typecheck")


def targets(
    root: dict[str, Any], folders: list[dict[str, Any]], changed: list[str]
) -> list[dict[str, Any]]:
    """Where the static checks run: ``{"folder", "profile", "files"}`` per
    place the delivery wrote in, *files* relative to that place."""
    found: list[dict[str, Any]] = []
    owners: dict[str | None, list[str]] = {}
    for path in changed:
        owners.setdefault(delivery_commands.folder_of(path, folders), []).append(path)
    for folder in folders:
        name = folder["folder"]
        if name in owners:
            files = [p.removeprefix(f"{name}/") for p in owners[name]]
            found.append({"folder": name, "profile": folder, "files": files})
    if None in owners:
        found.append({"folder": "", "profile": root, "files": owners[None]})
    return [t for t in found if any(runs(t["profile"], c) for c in CHECKS)]


def runs(profile: dict[str, Any], check: str) -> bool:
    """Whether *check* runs as a static check of this profile: a command the
    company or the deployment set, or one the project's own files declare
    (``stack_profiles``: its lint script, a ``tsconfig.json``, ruff or mypy
    configured). A stack's default command is not one: its tool may well
    not be installed."""
    if not profile.get(check):
        return False
    source = (profile.get("source") or {}).get(check)
    return source in ("company", "deployment") or check in (
        profile.get("declared") or []
    )


def _refused(target: dict[str, Any], check: str, command: str, why: str) -> dict:
    return {
        "kind": "static",
        "check": check,
        "folder": target["folder"],
        "command": command,
        "required": True,
        "exit_code": None,
        "refused": True,
        "reason": f"it may rewrite files ({why}); a check must not change the delivery",
    }


async def run(
    ctx: Context,
    changed: list[str] | None = None,
    outputs: dict[tuple[str, str], str] | None = None,
) -> None:
    """Run the lint and the type check where the delivery wrote (or where
    *changed*, the daemon's list of a sprint's changed files, says). With
    *outputs*, each run's output is kept there by ``(folder, check)``: a
    sprint's integration compares it with the same check at the base
    (``release/integration_baseline``)."""
    evidence = ctx.evidence
    if changed is None:
        changed = delivery_commands.changed_paths(evidence)
    if not changed:
        return
    places = targets(await ctx.profile(), await ctx.folders(), changed)
    planned = [
        (place, check, place["profile"][check])
        for place in places
        for check in CHECKS
        if runs(place["profile"], check)
    ]
    if not planned:
        return
    evidence["static_expected"] = [
        {"folder": place["folder"], "check": check} for place, check, _c in planned
    ]
    box, unavailable = await delivery_commands.sandbox_box(ctx)
    for place, check, command in planned:
        why = (
            edit_lint.writes_files(command, place["profile"]) if check == "lint" else ""
        )
        if why:
            record = _refused(place, check, command, why)
        else:
            record, output = await delivery_commands.run_in_folder(
                ctx, "static", place["folder"] or None, command, box, unavailable
            )
            record["check"] = check
            record.update(command_runs.static_reading(output, place["files"]))
            if outputs is not None:
                outputs[(place["folder"], check)] = output
        evidence.setdefault("command_runs", []).append(record)
