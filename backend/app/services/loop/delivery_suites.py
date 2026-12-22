"""The folders' suites and the every-delivery commands of a delivery (F5).

After the root's test run (``delivery_checks._run_tests``), a delivery runs:

- the test suite of each folder it wrote in
  (``delivery_commands.folders_to_run``, ``stack_roots.selected``: the
  files are the daemon's report of what it wrote, never the agent's list);
  a file in no folder runs the root's suite when there is one, and every
  folder's otherwise;
- the commands the company runs on every delivery (``every_delivery``),
  deprecated (issue #700, decision 6): each record carries the notice, and
  a command the task's pinned company standards already run as a
  ``command`` standard in the same folder is not run twice
  (``every_delivery_retired``).

Each runs through ``workspace.execute`` (``delivery_commands.run_in_folder``)
in the sandbox the company's policy names (``DELIVERY_SANDBOX``), as ``cd <folder> && <command>`` since the
daemon runs every command in the project's root, and is kept in
``evidence["command_runs"]`` with its folder, exit status and the sha256 the
backend computed over the output it received. The Verifier's
``required_commands`` check (``services/evidence/command_runs.py``) judges
them.

When the root has no suite of its own, ``test_run`` is the folders' suites
read together (``summary_of: "command_runs"``), so the per-criterion reading,
the gate and a sprint's integration read one test run as before. A
single-root project whose company names no folder and no every-delivery
command records nothing new.
"""

from __future__ import annotations

import asyncio
from typing import Any

from services.contracts import company_standards_drafts as drafts
from services.evidence import command_runs, criteria_tests, test_counts, wstg_tests
from services.loop import company_standards_delivery
from services.workspace import delivery_commands, stack_roots
from services.workspace.project_profile import Context
from services.workspace.workspace_daemon import TEST_OUTPUT_TAIL_CHARS


def _append(evidence: dict[str, Any], record: dict[str, Any]) -> None:
    evidence.setdefault("command_runs", []).append(record)


async def run(ctx: Context, root_command: str | None) -> None:
    """The touched folders' suites, then the every-delivery commands."""
    evidence = ctx.evidence
    chosen, why = await delivery_commands.folders_to_run(ctx, root_command)
    commands = ctx.every_delivery()
    if not chosen and not commands:
        return
    box, unavailable = await delivery_commands.sandbox_box(ctx)
    suites: list[tuple[dict[str, Any], str]] = []
    for folder in chosen:
        command = folder.get("test")
        if not command:
            continue
        if evidence.get("acceptance"):
            command = criteria_tests.verbose_command(command)
        command = test_counts.counted_command(command)
        record, output = await delivery_commands.run_in_folder(
            ctx, "suite", folder["folder"], command, box, unavailable
        )
        record["source"] = (folder.get("source") or {}).get("test")
        criteria_tests.record_failures(record, output)
        record["counts"] = test_counts.read(output)
        _append(evidence, record)
        suites.append((record, output))
    if chosen:
        evidence["folders_run"] = {
            "folders": [f["folder"] for f in chosen],
            "reason": why,
            "without_suite": [f["folder"] for f in chosen if not f.get("test")],
        }
    commands = await _not_retired(ctx, commands)
    for entry in commands:
        record, _output = await delivery_commands.run_in_folder(
            ctx,
            "every_delivery",
            entry.get("folder"),
            entry["command"],
            box,
            unavailable,
        )
        record["deprecated"] = stack_roots.EVERY_DELIVERY_DEPRECATION
        _append(evidence, record)
    if not root_command and suites:
        summarise(evidence, suites)


async def _not_retired(
    ctx: Context, commands: list[dict[str, str]]
) -> list[dict[str, str]]:
    """The every-delivery commands the task's pinned company standards do not
    already enforce (issue #700, decision 6: one mechanism). A command is
    retired only when a pinned standard runs the same command in the same
    folder, is ``blocking`` and applies to every delivery (no ``paths``):
    anything less, and the legacy command still runs (fail closed). The ones
    left out are listed in ``evidence["every_delivery_retired"]`` with the
    standard that runs them."""
    item_id = ctx.sprint.get("item_id")
    if not commands or item_id is None:
        return commands
    try:
        pin = await asyncio.to_thread(
            company_standards_delivery.pinned,
            ctx.engine,
            ctx.company().get("id"),
            item_id,
        )
    except Exception:  # noqa: BLE001 - Run them all: never fewer checks on a failed read.
        return commands
    standards = (pin or {}).get("standards") or []
    kept, retired = [], []
    for entry in commands:
        standard = next(
            (
                s.get("id")
                for s in standards
                if drafts.replaces_every_delivery(s, entry)
            ),
            None,
        )
        if standard:
            retired.append({**entry, "standard": standard, "set_id": pin.get("set_id")})
        else:
            kept.append(entry)
    if retired:
        ctx.evidence["every_delivery_retired"] = retired
    return kept


def summarise(
    evidence: dict[str, Any], suites: list[tuple[dict[str, Any], str]]
) -> None:
    """``test_run`` as the folders' suites read together, for a root without
    a suite of its own: the first failure's exit status, else the first run
    that could not happen (no exit status), else 0."""
    records = [r for r, _o in suites]
    outcomes = [command_runs.outcome_of(r, evidence)[0] for r in records]
    failed = [r for r, o in zip(records, outcomes, strict=True) if o == "refuted"]
    # A suite that exited 0 without a passing test did run: ``tests_run`` reads
    # the counts of all of them together (``test_counts``).
    blocked = [
        r
        for r, o in zip(records, outcomes, strict=True)
        if o == "unverifiable" and r.get("exit_code") != 0
    ]
    # Exited non-zero, but only for acceptance tests not implemented yet:
    # ``tests_run`` excuses them again from the failing tests read below.
    excused = [r for r in records if r.get("exit_code") not in (0, None)]
    output = "".join(o for _r, o in suites)
    test_run: dict[str, Any] = {
        "command": "; ".join(r.get("run") or r["command"] for r in records),
        "summary_of": "command_runs",
        "folders": [r["folder"] for r in records],
        "output_tail": output[-TEST_OUTPUT_TAIL_CHARS:],
        "output_bytes": len(output),
        "output_truncated": len(output) > TEST_OUTPUT_TAIL_CHARS,
        "timed_out": False,
        "reason": None,
    }
    if failed:
        first = failed[0]
        test_run["timed_out"] = bool(first.get("timed_out"))
        test_run["exit_code"] = first.get("exit_code")
        if first.get("timed_out"):
            test_run["timeout_seconds"] = first.get("timeout_seconds")
        test_run["output_tail"] = first.get("output_tail") or ""
        conclusion = "timed_out" if first.get("timed_out") else "failure"
    elif blocked:
        test_run["exit_code"] = None
        test_run["reason"] = command_runs.outcome_of(blocked[0], evidence)[1]
        conclusion = None
    elif excused:
        test_run["exit_code"] = excused[0]["exit_code"]
        conclusion = "failure"
    else:
        test_run["exit_code"] = 0
        conclusion = "success"
    evidence["test_run"] = test_run
    if conclusion:
        evidence["ci"] = {
            "source": "workspace daemon",
            "ref": test_run["command"],
            "conclusion": conclusion,
        }
    criteria_tests.record_results(evidence, output)
    wstg_tests.record(evidence, output)
