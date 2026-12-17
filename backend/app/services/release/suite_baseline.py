"""The merged tree's suite beside the same suite at the base, by failing test id (issue #781, point 4).

The integration judged the project's test command by its exit status, so a
test that already failed at the base failed every integration, and with it
every resolution DevOps or a person made, and a new failure could hide behind
an old one. The type check and the lint are compared with the base
(``integration_baseline``) because their output is one keyed line per error;
a suite's output has no such shape, so the ids come from a JUnit report the
platform produced and read itself: pytest's ``--junitxml`` at a path the
daemon names, read back by the daemon (``vscode-daemon/junit_report.py``)
and parsed here (``suite_report``). An agent never hands a report over.

When the test command at the integrated commit exits 1 (pytest's "tests
failed") and is one pytest run (``single_pytest``: an optional ``cd <dir> &&``,
then ``pytest``, ``py.test`` or ``python -m pytest``, optionally behind
``poetry``/``uv``/``pipenv``/``pdm run``, with no other shell operator, so
the report covers the whole command), the same command runs in the detached
worktree the daemon made at the base (``base_worktree``, at ``base_commit``).
Then, as SWE-bench's harness grades FAIL_TO_PASS and PASS_TO_PASS by test id:

- a test failing at the integrated commit that passed, was skipped or did not
  exist at the base is new: the sprint's (``new``);
- a test that failed at both but is defined in a file the sprint changed
  (``changed_files``, which holds every file a conflict or a resolution
  touched) is never excused (``own``);
- a test that passed at the base and did not pass at the integrated commit
  (skipped, or not run at all: ``-x`` stopped early, or it was deleted) is
  the sprint's too (``not_passing``, PASS_TO_PASS).

Only when every failure is a test that failed at the base, in a file the
sprint did not change, and nothing else is lost, is the suite excused
(``only_base_failures``); the integration then reads as tested, with the
failures named. Anything else (a run that did not finish, another exit
status, a command that is more than one pytest run, a missing or unreadable
report at either commit, an exit status the report contradicts) is
``unverifiable`` and the suite is judged by its exit status, as before:
never as a pass. Residual: a test that failed at the base for one reason and
fails at the integrated commit for another reads as the base's.
"""

from __future__ import annotations

import os
import re
import shlex
from typing import Any

from services.release import suite_report
from services.workspace import delivery_commands
from services.workspace.project_profile import Context

REPORT = "junit"  # ``evidence["test_report"]``: ask the daemon for one.
MAX_SHOWN = 20
ONLY_BASE, NEW_FAILURES, UNVERIFIABLE = (
    "only_base_failures",
    "new_failures",
    "unverifiable",
)
_CD = re.compile(r"^cd\s+[^\s;&|<>`$(){}]+\s*&&\s*", re.DOTALL)
_OPERATORS = re.compile(r"[;&|<>`$(){}\n\r]")
_RUNNERS = ("poetry", "uv", "pipenv", "pdm")
_PYTHON = re.compile(r"python(?:\d+(?:\.\d+)?)?(?:\.exe)?")
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)


def single_pytest(command: str) -> str | None:
    """Why *command* is not one pytest run whose report covers it, or ``None``."""
    rest = _CD.sub("", (command or "").strip(), count=1)
    if _OPERATORS.search(rest):
        return "the command is more than one pytest run (a shell operator)"
    try:
        words = shlex.split(rest)
    except ValueError:
        return "the command cannot be split into words"
    while words and _ASSIGN.fullmatch(words[0]):
        words = words[1:]
    if len(words) >= 2 and words[0] in _RUNNERS and words[1] == "run":
        words = words[2:]
    program = os.path.basename(words[0]) if words else ""
    if program in ("pytest", "py.test"):
        return None
    if _PYTHON.fullmatch(program) and words[1:3] == ["-m", "pytest"]:
        return None
    return "the command is not a pytest run, the only runner whose report the daemon asks for"


def _module_parts(case_id: str) -> list[str]:
    return [p for p in case_id.split("::", 1)[0].split(".") if p]


def touched(case_id: str, file: str | None, changed: list[str]) -> bool:
    """Whether the test *case_id* (pytest's dotted ``classname``, or its
    ``file``) is defined in one of *changed*: a suffix of a changed ``.py``
    file's path is a prefix of the dotted name. It errs towards yes."""
    parts = _module_parts(case_id)
    for raw in changed:
        path = str(raw).replace("\\", "/").removeprefix("./")
        if file and (
            path == file or path.endswith("/" + file) or file.endswith("/" + path)
        ):
            return True
        if not path.endswith(".py"):
            continue
        segments = [s for s in path[:-3].split("/") if s]
        if any(
            parts[: len(segments) - k] == segments[k:] for k in range(len(segments))
        ):
            return True
    return False


def summary(report: dict[str, Any]) -> dict[str, Any]:
    """What the integration keeps of a report: never its cases."""
    if report.get("state") != suite_report.READ:
        return {k: report.get(k) for k in ("state", "reason")}
    return {
        "state": report["state"],
        "sha256": report["sha256"],
        "bytes": report["bytes"],
        "tests": len(report["outcomes"]),
        "failed": len(suite_report.failing(report)),
    }


def _shown(name: str, ids: list[str]) -> dict[str, Any]:
    return {name: ids[:MAX_SHOWN], f"{name}_count": len(ids)} if ids else {}


def judge(
    head: dict[str, Any],
    base: dict[str, Any],
    base_run: dict[str, Any],
    changed: list[str],
    base_commit: str | None,
) -> dict[str, Any]:
    """What the base run says of the failures at the integrated commit; pure."""
    kept = {
        "commit": base_commit,
        "command": base_run.get("command"),
        "exit_code": base_run.get("exit_code"),
        "report": summary(base),
    }
    code = base_run.get("exit_code")
    if base_run.get("timed_out") or not isinstance(code, int) or isinstance(code, bool):
        why = base_run.get("reason") or "it did not finish"
        return {**kept, "outcome": UNVERIFIABLE, "reason": f"at the base: {why}"[:300]}
    if code not in (0, 1):
        return {
            **kept,
            "outcome": UNVERIFIABLE,
            "reason": f"at the base it exited {code}",
        }
    if base.get("state") != suite_report.READ:
        return {
            **kept,
            "outcome": UNVERIFIABLE,
            "reason": f"the report at the base: {base.get('reason')}"[:300],
        }
    if (code == 0) == bool(suite_report.failing(base)):
        return {
            **kept,
            "outcome": UNVERIFIABLE,
            "reason": f"at the base it exited {code}, which its report contradicts",
        }
    now, before = head["outcomes"], base["outcomes"]
    files = head.get("files") or {}
    failed = suite_report.failing(head)
    new = [t for t in failed if before.get(t) != suite_report.FAIL]
    own = [
        t
        for t in failed
        if before.get(t) == suite_report.FAIL and touched(t, files.get(t), changed)
    ]
    lost = [
        t
        for t, outcome in before.items()
        if outcome == suite_report.PASS
        and now.get(t) not in (suite_report.PASS, suite_report.FAIL)
    ]
    earlier = [t for t in failed if t not in set(new) | set(own)]
    found = {
        **kept,
        "failing_count": len(failed),
        **_shown("already_failing", earlier),
        **_shown("new", new),
        **_shown("own", own),
        **_shown("not_passing", lost),
    }
    return {**found, "outcome": NEW_FAILURES if new or own or lost else ONLY_BASE}


def _not_comparable(
    test_run: dict[str, Any], head: dict[str, Any], reply: dict[str, Any]
) -> str | None:
    code, command = test_run.get("exit_code"), test_run.get("command") or ""
    if code != 1 or isinstance(code, bool):
        return f'`{command}` exited {code}, not pytest\'s "tests failed" (1)'
    why = single_pytest(command)
    if why:
        return why
    if head.get("state") != suite_report.READ:
        return f"the report at the integrated commit: {head.get('reason')}"
    if not suite_report.failing(head):
        return "the report at the integrated commit names no failing test, though the run exited 1"
    if not isinstance(reply.get("changed_files"), list):
        return (
            "the daemon did not report the files the sprint changed (an older daemon)"
        )
    if not reply.get("base_worktree"):
        return "the daemon made no worktree at the base (an older daemon)"
    return None


async def run(
    nats_client: Any,
    engine: Any,
    sprint: dict[str, Any],
    reply: dict[str, Any],
    test_run: dict[str, Any],
    report_field: Any,
) -> None:
    """Keep the report's ``report`` on *test_run* and, when the suite failed,
    its ``baseline``: the same command at the base, judged by test id.

    *reply* is the daemon's integration reply; *report_field* the
    ``test_report`` of its ``workspace.execute`` reply at the integrated commit."""
    if not test_run.get("command") or test_run.get("exit_code") is None:
        return
    head = suite_report.read(report_field)
    test_run["report"] = summary(head)
    if test_run.get("exit_code") == 0 or test_run.get("timed_out"):
        return
    why = _not_comparable(test_run, head, reply)
    if why:
        test_run["baseline"] = {"outcome": UNVERIFIABLE, "reason": why[:300]}
        return
    ctx = Context(
        nats_client,
        sprint,
        {"workspace_root": reply["base_worktree"], "test_report": REPORT},
        engine,
    )
    await delivery_commands.prepare_stack_image(ctx)
    await delivery_commands.install_dependencies(ctx)
    await delivery_commands.run_tests(ctx, test_run["command"])
    test_run["baseline"] = judge(
        head,
        suite_report.read(ctx.evidence.get("test_report_reply")),
        ctx.evidence.get("test_run") or {},
        reply["changed_files"],
        reply.get("base_commit"),
    )


def excused(test_run: dict[str, Any] | None) -> bool:
    """Whether every failure at the integrated commit already failed at the base."""
    test_run = test_run or {}
    return (
        (test_run.get("baseline") or {}).get("outcome") == ONLY_BASE
        and test_run.get("exit_code") == 1
        and not test_run.get("timed_out")
    )


def sentence(test_run: dict[str, Any] | None) -> str | None:
    """What the base run adds to the suite's observation, or ``None``."""
    baseline = (test_run or {}).get("baseline")
    if not isinstance(baseline, dict):
        return None
    at = f"at the base {str(baseline.get('commit') or '')[:7]}".rstrip()
    outcome = baseline.get("outcome")
    if outcome == ONLY_BASE:
        return (
            f"all {baseline.get('failing_count')} failing test(s) already failed {at} "
            f"with the same command, in files the sprint did not change: "
            + ", ".join(baseline.get("already_failing") or [])
        )[:900]
    if outcome == NEW_FAILURES:
        parts = [
            f"{baseline[f'{key}_count']} {text}: " + ", ".join(baseline.get(key) or [])
            for key, text in (
                ("new", f"failing test(s) that passed or did not exist {at}"),
                (
                    "own",
                    "failing test(s) that also failed at the base but are defined in files the sprint changed",
                ),
                ("not_passing", f"test(s) that passed {at} and did not pass here"),
            )
            if baseline.get(f"{key}_count")
        ]
        return "; ".join(parts)[:900]
    return f"not compared with the base: {baseline.get('reason') or 'unknown'}"


__all__ = [
    "REPORT",
    "excused",
    "judge",
    "run",
    "sentence",
    "single_pytest",
    "summary",
    "touched",
]
