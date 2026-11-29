"""The platform's safe autofix of a delivery, committed apart (issue #782).

In the #780 rerun a delivery reached review with an unused import: a fix any
linter makes on its own. Before the tests, the platform runs the project's
own fixer on the files the delivery wrote, in the sandbox, and commits what
it changed as a commit of its own on the task's branch. What the fixer cannot
fix is left for the static checks (``delivery_static``), which send the
delivery back with the exact lines. Taken from pre-commit.ci and the
autofix bots, which push their fixes as a separate commit by the bot, and
from Copilot cloud agent, which runs the linter before it pushes (design only,
no code).

Which fixer, only where the project itself declares its linter
(``stack_profiles``, ``declared``):

- ESLint, when the package's ``lint`` script runs ``eslint``:
  ``npx --no-install eslint --fix -- <files>``;
- Ruff, when the project configures it:
  ``[runner] python -m ruff check --fix --quiet -- <files>`` (Ruff's
  default: safe fixes only, never ``--unsafe-fixes``).

And the company's ``autofix_commands`` (``stack_roots``): commands that
regenerate files from the repository, with the files they write. La
Fabrique's own runs ``python3 scripts/protected_paths_data.py --grow-only``:
a delivery that adds a test importing the evidence needs that test in
``protected_list.json`` and ``.github/CODEOWNERS``, bookkeeping that cost
sprint 6's task 22 its three reworks. Only the files a command names are
committed, and only when the delivery changed code. ``--grow-only`` writes
nothing when protection would shrink, so a person decides that.

Never a formatter, never a file the delivery did not write (but the files an
autofix command regenerates), never QA's
acceptance tests (their hashes guard them, ``acceptance``), and nothing in
QA's own test-writing task. Only under the Git workflow, and only when every
daemon announces ``workspace.git.commit``: a fix that could not be committed
would leave tests judging files the branch does not have.

What changed is the daemon's sha256 of each file before and after
(``workspace.hash``), never the fixer's output. ``evidence["autofix"]``
keeps the runs, the files fixed and the commit; ``git.commit`` becomes that
commit (the branch's tip, which the tests and the Verifier then judge, and
which a publish pins), the agent's own kept as ``git.agent_commit``. A fix
on disk that the daemon then failed to commit is ``not_committed``, and the
delivery is unverifiable (``required_checks``).
"""

from __future__ import annotations

import logging
import shlex
from pathlib import PurePosixPath
from typing import Any

from services.evidence.criteria_tests import ACCEPTANCE_KIND
from services.loop import delivery_static
from services.workspace import daemon_liveness, delivery_commands
from services.workspace.project_profile import Context

logger = logging.getLogger(__name__)

SUBJECT = "workspace.git.commit"
ESLINT_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
RUFF_SUFFIXES = (".py", ".pyi")
MAX_FILES = 100
# Prose: a delivery of only these regenerates nothing (``required_checks``).
DOC_SUFFIXES = frozenset({".md", ".markdown", ".rst", ".txt", ".adoc"})
OUTPUT_TAIL = 1000


def fixer(profile: dict[str, Any]) -> tuple[str, str, tuple[str, ...]] | None:
    """``(tool, command prefix, suffixes)`` of the project's own fixer, or ``None``."""
    if "lint" not in (profile.get("declared") or []):
        return None
    script = str(profile.get("lint_script") or "")
    if "eslint" in script.split():
        return "eslint", "npx --no-install eslint --fix --", ESLINT_SUFFIXES
    lint = str(profile.get("lint") or "")
    if "python -m ruff check" in lint:
        runner = lint.split("python -m ruff check")[0]
        return (
            "ruff",
            f"{runner}python -m ruff check --fix --quiet --",
            RUFF_SUFFIXES,
        )
    return None


def plan(places: list[dict[str, Any]], guarded: set[str]) -> list[dict[str, Any]]:
    """Per place the delivery wrote in: the fixer's command on its files."""
    planned = []
    for place in places:
        found = fixer(place["profile"])
        if not found:
            continue
        tool, prefix, suffixes = found
        folder = place["folder"]
        files = [
            f
            for f in place["files"]
            if PurePosixPath(f).suffix in suffixes
            and (f"{folder}/{f}" if folder else f) not in guarded
        ][:MAX_FILES]
        if files:
            command = f"{prefix} {' '.join(shlex.quote(f) for f in files)}"
            full = [f"{folder}/{f}" if folder else f for f in files]
            planned.append(
                {"folder": folder, "tool": tool, "command": command, "files": full}
            )
    return planned


def _guarded(evidence: dict[str, Any]) -> set[str]:
    acceptance = evidence.get("acceptance") or {}
    return {
        *(acceptance.get("test_hashes") or {}),
        *(acceptance.get("other_test_hashes") or {}),
        *(acceptance.get("test_files") or []),
    }


def message(planned: list[dict[str, Any]]) -> str:
    tools = ", ".join(sorted({p["tool"] for p in planned}))
    regenerated = [p["command"] for p in planned if p["tool"] == "regenerate"]
    body = "".join(f"Regenerated by: {command}\n" for command in regenerated)
    return (
        f"La Fabrique autofix: {tools} on the delivery's files\n\n"
        f"{body}Fabrique-Autofix: {tools}\n"
    )


async def run(ctx: Context) -> None:
    """Fix what the project's linter fixes on its own, and commit it apart."""
    evidence = ctx.evidence
    changed = delivery_commands.changed_paths(evidence)
    acceptance = evidence.get("acceptance") or {}
    if not changed or acceptance.get("kind") == ACCEPTANCE_KIND:
        return
    places = delivery_static.targets(await ctx.profile(), await ctx.folders(), changed)
    planned = plan(places, _guarded(evidence))
    if any(PurePosixPath(p).suffix.lower() not in DOC_SUFFIXES for p in changed):
        planned += [
            {
                "folder": "",
                "tool": "regenerate",
                "command": entry["command"],
                "files": list(entry["files"]),
            }
            for entry in ctx.autofix_commands()
        ]
    if not planned:
        return
    git = evidence.get("git") or {}
    record: dict[str, Any] = {"runs": [], "fixed": [], "commit": None}
    evidence["autofix"] = record
    if not (git.get("branch") and git.get("repository")):
        record["skipped"] = "no task branch to commit a fix to (Git workflow off)"
        return
    if daemon_liveness.announces(SUBJECT) is not True:
        record["skipped"] = f"the daemons do not all announce {SUBJECT}"
        return
    paths = list(dict.fromkeys(p for entry in planned for p in entry["files"]))
    try:
        before = await delivery_commands.hash_files(ctx, paths)
    except Exception as exc:  # noqa: BLE001 - No baseline: nothing is run.
        record["skipped"] = f"the files could not be hashed ({type(exc).__name__})"
        return
    box, unavailable = await delivery_commands.sandbox_box(ctx)
    for entry in planned:
        run, _output = await delivery_commands.run_in_folder(
            ctx, "autofix", entry["folder"] or None, entry["command"], box, unavailable
        )
        record["runs"].append(
            {
                "folder": entry["folder"],
                "tool": entry["tool"],
                "command": entry["command"],
                "exit_code": run.get("exit_code"),
                "timed_out": run.get("timed_out"),
                "reason": run.get("reason"),
                "output_sha256": run.get("output_sha256"),
                "output_tail": (run.get("output_tail") or "")[-OUTPUT_TAIL:],
            }
        )
    try:
        after = await delivery_commands.hash_files(ctx, paths)
    except Exception as exc:  # noqa: BLE001 - Unknown what changed: unverifiable.
        record["not_committed"] = (
            f"the files could not be hashed ({type(exc).__name__})"
        )
        return
    fixed = [p for p in paths if p in before and after.get(p) != before[p]]
    record["fixed"] = fixed
    if not fixed:
        return
    try:
        reply = await delivery_commands.commit_paths(ctx, fixed, message(planned))
    except Exception as exc:  # noqa: BLE001 - The daemon did not commit.
        reply = {"error": {"message": str(exc) or type(exc).__name__}}
    commit = reply.get("commit") if isinstance(reply, dict) else None
    if not commit:
        error = (reply or {}).get("error") if isinstance(reply, dict) else None
        record["not_committed"] = (
            (error or {}).get("message") if isinstance(error, dict) else str(error)
        ) or "the daemon reported no commit"
        logger.warning("Autofix not committed: %s", record["not_committed"])
        return
    record["commit"] = commit
    record["parent"] = reply.get("parent")
    if git.get("commit"):
        git["agent_commit"] = git["commit"]
    git["commit"] = commit


def note(evidence: dict[str, Any] | None) -> str:
    """A line for the delivery's comment: what the platform fixed and committed,
    so the next attempt reads those files again before editing them."""
    record = (evidence or {}).get("autofix") or {}
    fixed = record.get("fixed") or []
    if record.get("commit") and fixed:
        shown = ", ".join(fixed[:5]) + (
            f" and {len(fixed) - 5} more" if len(fixed) > 5 else ""
        )
        return (
            f". The platform's autofix changed {shown} (commit "
            f"{str(record['commit'])[:7]}): read them again before editing"
        )
    if record.get("not_committed"):
        return f". The platform's autofix could not be committed: {record['not_committed']}"
    return ""
