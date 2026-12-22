"""The Verifier's ``required_commands`` check: every command a delivery had to run.

Beside the root's test run (``tests_run``), a delivery runs the suites of the
folders it wrote in, their installs when a manifest changed, and the commands
the company runs on every delivery (``services/workspace/stack_roots.py``,
``services/loop/delivery_suites.py``). Each is kept in
``evidence["command_runs"]`` as the daemon replied: the folder, the command,
the exit status and the sha256 of the output that the backend computed over
the bytes it received. Never the agent's report of its own run: that is a
claim, and it is not read here.

- any required command that failed (a non-zero exit, a timeout) refutes;
- one that could not run (a runtime that is not installed, a refusal by the
  command policy, no exit status) leaves the delivery unverifiable, and so
  does a suite that found no tests (``test_collection``);
- a suite whose only failures are the acceptance tests of criteria not
  implemented yet passes, as ``tests_run`` excuses them, only when the list
  of its failures is whole (``criteria_tests.complete_failures``);
- a suite that exited 0 without one passing test is unverifiable when the
  delivery changed code in its folder (``test_counts.judge``);
- an every-delivery command whose own file the delivery changed refutes,
  whatever it exited: a check the delivery rewrote is not evidence about
  that delivery (POSITIONING: the party being recorded does not supply the
  measure). On 2026-11-23 a QA task in sprint 4 rewrote
  ``scripts/check_file_sizes.py`` and ``scripts/check_architecture.py``, the
  two checks that judged it. The changed paths are the daemon's report of
  what it wrote (``protected_check.observed_paths``), never the agent's;
- a static check (the folder's lint or type check, kind ``static``, issue
  #782) is judged on the files the delivery changed, as reviewdog's
  ``-filter-mode=file`` does: an error that names one of them refutes, with
  those lines; errors only in other files (a repository that already had
  them) pass with a note; a non-zero exit whose output names no source file
  at all (a configuration error) leaves the delivery unverifiable.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from typing import Any

from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE
from services.evidence import (
    criteria_tests,
    protected_check,
    test_collection,
    test_counts,
)

CHECK_NAME = "required_commands"
# What a shell or an interpreter prints when the program itself is missing.
_UNAVAILABLE_EXIT = (126, 127)
_UNAVAILABLE = (
    re.compile(r"command not found", re.IGNORECASE),
    re.compile(r"is not recognized as an internal or external command", re.IGNORECASE),
    re.compile(r"executable file not found", re.IGNORECASE),
    # ``python -m pytest`` without pytest; an import error inside a test is
    # ``ModuleNotFoundError: No module named 'x'``, with the quotes.
    re.compile(r"^\S*python[\d.]*(?:\.exe)?: No module named [\w.]+\s*$", re.MULTILINE),
    # ``npx --no-install tsc`` without TypeScript; ``npm run x`` without the script.
    re.compile(r"could not determine executable to run", re.IGNORECASE),
    re.compile(r"npm (?:ERR!|error) Missing script", re.IGNORECASE),
)
_KINDS = {
    "install": "install",
    "suite": "suite",
    "every_delivery": "check",
    "static": "static check",
}
# A source file named in a linter's or type checker's output.
_SOURCE = re.compile(
    r"[\w./\\-]+\.(?:[cm]?[jt]sx?|py|pyi|go|rs|rb|php|java|kt|cs|vue|svelte)\b"
)
ERROR_LINES = 20
# The files a command runs, by how they are named on its command line.
_SCRIPT_SUFFIXES = (".py", ".sh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1")


def _normal(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/"))


def command_files(command: str, folder: str = "") -> list[str]:
    """The repository paths *command* names as files it runs: a token with a
    script suffix, resolved from *folder* (the repository root when empty)."""
    try:
        tokens = shlex.split(command or "")
    except ValueError:
        tokens = (command or "").split()
    found: list[str] = []
    for token in tokens:
        token = token.strip("'\"")
        if not token.lower().endswith(_SCRIPT_SUFFIXES) or token.startswith(("-", "/")):
            continue
        path = _normal(posixpath.join(folder, token) if folder else token)
        if not path.startswith("../") and path not in found:
            found.append(path)
    return found


def rewritten_by_delivery(
    record: dict[str, Any], evidence: dict[str, Any] | None
) -> list[str]:
    """The files of an every-delivery command that this delivery changed."""
    if record.get("kind") != "every_delivery":
        return []
    changed = {_normal(p) for p in protected_check.observed_paths(evidence) or []}
    return [
        path
        for path in command_files(
            str(record.get("command") or ""), record.get("folder") or ""
        )
        if path in changed
    ]


def _named(path: str) -> re.Pattern[str]:
    # The path as a whole token or as the end of a longer one (ESLint prints
    # absolute paths, tsc and ruff relative ones; Windows separators too).
    tail = re.escape(path).replace("/", r"[/\\]")
    return re.compile(rf"(?:^|[\s/\\'\"(]){tail}(?=$|[\s:(,'\"])", re.MULTILINE)


def static_reading(output: str, files: list[str]) -> dict[str, Any]:
    """What a static check's *output* says about *files* (paths relative to
    the folder it ran in): the ones it names, its lines that name them, and
    whether it names any source file at all. Computed by the backend over
    the bytes the daemon sent."""
    patterns = {path: _named(path) for path in files}
    named = [path for path, pattern in patterns.items() if pattern.search(output)]
    lines = [
        line.rstrip()[:300]
        for line in output.splitlines()
        if any(patterns[path].search(line) for path in named)
    ]
    return {
        "judged_files": list(files),
        "errors_in": named[:50],
        "error_lines": lines[:ERROR_LINES],
        "names_files": bool(_SOURCE.search(output)),
    }


def _static_outcome(record: dict[str, Any], target: str, code: int) -> tuple[str, str]:
    errors = record.get("errors_in") or []
    if errors:
        lines = "; ".join(record.get("error_lines") or [])[:600]
        return VERDICT_REFUTED, (
            f"{target} exited {code} with errors in files this delivery changed "
            f"({', '.join(errors[:5])})" + (f": {lines}" if lines else "")
        )
    if not record.get("names_files"):
        first = (record.get("output_tail") or "").strip()[-300:]
        return VERDICT_UNVERIFIABLE, (
            f"{target} exited {code} without naming a source file "
            f"(a configuration problem?)" + (f": {first}" if first else "")
        )
    return "pass", (
        f"{target} exited {code}, with errors only in files this delivery did "
        "not change (not judged here)"
    )


def unavailable(record: dict[str, Any]) -> bool:
    """Whether the command never ran because what it calls is not there."""
    code = record.get("exit_code")
    if code in _UNAVAILABLE_EXIT:
        return True
    if not isinstance(code, int) or code == 0:
        return False
    text = f"{record.get('output_tail') or ''}\n{record.get('reason') or ''}"
    return any(p.search(text) for p in _UNAVAILABLE)


def outcome_of(
    record: dict[str, Any], evidence: dict[str, Any] | None = None
) -> tuple[str, str]:
    """``(outcome, observation)`` of one recorded run."""
    where = f" in {record['folder']}/" if record.get("folder") else ""
    target = f"`{record.get('command')}`{where}"
    rewritten = rewritten_by_delivery(record, evidence)
    if rewritten:
        return VERDICT_REFUTED, (
            f"{target} checks this delivery, and the delivery changed "
            f"{', '.join(rewritten)}: a check the delivery rewrote is not evidence "
            "about it. Restore the file, or a person decides on the change"
        )
    if record.get("refused"):
        reason = record.get("reason") or "refused"
        return VERDICT_UNVERIFIABLE, f"{target} refused by the command policy: {reason}"
    if record.get("timed_out"):
        return VERDICT_REFUTED, f"{target} did not finish in time (killed)"
    code = record.get("exit_code")
    if not isinstance(code, int) or isinstance(code, bool):
        reason = record.get("reason") or "no exit status reported"
        return VERDICT_UNVERIFIABLE, f"{target} not run: {reason}"
    if code == 0 and record.get("kind") == "suite":
        said = test_counts.judge(record, evidence, target)
        return said["outcome"], said["observation"]
    if code == 0:
        return "pass", f"{target} exited 0"
    if unavailable(record):
        first = next(
            (
                line.strip()
                for line in (record.get("output_tail") or "").splitlines()
                if line.strip()
            ),
            "",
        )[:200]
        return (
            VERDICT_UNVERIFIABLE,
            f"{target} could not run (exit {code}): {first or 'not installed'}",
        )
    if record.get("kind") == "static" and isinstance(record.get("judged_files"), list):
        return _static_outcome(record, target, code)
    if record.get("kind") == "suite" and (why := test_collection.no_tests(record)):
        # Configuration, not code: the suite's command found nothing to run.
        return VERDICT_UNVERIFIABLE, f"{target}: {why}"
    if record.get("kind") == "suite":
        excused_all, excused = criteria_tests.excused_among(
            criteria_tests.complete_failures(record),
            (evidence or {}).get("acceptance") or {},
        )
        if excused_all:
            return "pass", (
                f"{target} exited {code}: only the acceptance tests of criteria "
                f"not implemented yet failed ({', '.join(excused)})"
            )
    tail = (record.get("output_tail") or "").strip()[-300:]
    return VERDICT_REFUTED, f"{target} exited {code}" + (f": {tail}" if tail else "")


def check(evidence: dict[str, Any] | None) -> dict[str, Any] | None:
    """``required_commands``: absent when the delivery ran none."""
    records = [
        r for r in (evidence or {}).get("command_runs") or [] if isinstance(r, dict)
    ]
    if not records:
        return None
    runs, outcomes, texts = [], set(), []
    for record in records:
        outcome, text = outcome_of(record, evidence)
        outcomes.add(outcome)
        texts.append(f"{_KINDS.get(record.get('kind'), 'command')}: {text}")
        runs.append(
            {
                "kind": record.get("kind"),
                "folder": record.get("folder") or "",
                "command": record.get("command"),
                "exit_code": record.get("exit_code"),
                "output_sha256": record.get("output_sha256"),
                "outcome": outcome,
            }
        )
    if VERDICT_REFUTED in outcomes:
        verdict = VERDICT_REFUTED
    elif VERDICT_UNVERIFIABLE in outcomes:
        verdict = VERDICT_UNVERIFIABLE
    else:
        verdict = "pass"
    return {
        "name": CHECK_NAME,
        "outcome": verdict,
        "observation": "; ".join(texts),
        "runs": runs,
    }


def failed(evidence: dict[str, Any] | None) -> bool:
    """Whether a required command failed (not one that could not run)."""
    return any(
        outcome_of(r, evidence)[0] == VERDICT_REFUTED
        for r in (evidence or {}).get("command_runs") or []
        if isinstance(r, dict)
    )
