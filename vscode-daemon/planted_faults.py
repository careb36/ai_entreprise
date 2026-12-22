"""``workspace.faults``: do the tests notice when the delivered code is broken?

The backend names the lines a delivery wrote and the tests of its criteria.
This daemon makes small faults on those lines, one at a time, and runs the
tests against each (mutation testing: DeMillo, Lipton and Sayward, 1978). A
test that still passes with the fault in place did not depend on that line.

- **The project is never changed.** The faulty file is written in a temporary
  folder of this daemon and mounted read-only over the original inside the
  sandbox (``sandbox.run_sandboxed``), so a daemon that dies halfway leaves
  nothing behind. ``host`` mode has no mounts and is refused.
- **A control run first**, with nothing planted: when it does not exit 0, no
  fault says anything and none is run.
- **The daemon reports, the backend judges.** Each fault carries its place,
  what was changed and how the run ended (``exit_code`` or ``timed_out``).
  The faults follow from the file's text alone, so the same delivery gets the
  same ones, and nobody but this daemon chooses them.
- **Bounded**: at most ``MAX_FAULTS`` faults and ``MAX_SECONDS`` in all; a
  fault not run for lack of time is counted in ``not_run``.

Python only. A fault is one token replaced (``FAULTS``: a comparison, an
arithmetic or boolean operator, a constant) and the result must still compile.
Some faults change nothing anyone can observe, so a share below 1 is normal.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import keyword
import logging
import os
import tempfile
import time
import tokenize
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any

import command_policy
import sandbox
import shell_exec

logger = logging.getLogger("fabrique-daemon.faults")

MAX_FAULTS = 20
MAX_SECONDS = 900
MAX_FILE_BYTES = 512 * 1024
MIN_RUN_SECONDS = 10
# A fault may loop forever: a run past this many times the control's is over.
SLOWER = 5
FAULTS = {
    "==": "!=", "!=": "==", "<": "<=", "<=": "<", ">": ">=", ">=": ">",
    "+": "-", "-": "+", "*": "+", "/": "*", "//": "*", "%": "+",
    "+=": "-=", "-=": "+=", "and": "or", "or": "and", "True": "False", "False": "True",
}  # fmt: skip
_BINARY = ("+", "-", "*", "/", "//", "%")


def _is_operand(token: tokenize.TokenInfo | None) -> bool:
    """Whether *token* can end a value, so an operator after it is binary."""
    if token is None:
        return False
    if token.type == tokenize.NAME:
        return not keyword.iskeyword(token.string) or token.string in ("True", "False", "None")
    return token.type in (tokenize.NUMBER, tokenize.STRING) or token.string in (")", "]", "}")


def _replacement(token: tokenize.TokenInfo, before: tokenize.TokenInfo | None) -> str | None:
    if token.type == tokenize.NUMBER:
        return str(int(token.string) + 1) if token.string.isdecimal() else None
    if token.type not in (tokenize.OP, tokenize.NAME):
        return None
    if token.string in _BINARY and not _is_operand(before):
        return None  # ``-x``, ``*args``, ``f(a, *, b)``.
    return FAULTS.get(token.string)


def faults_of(text: str, lines: list[tuple[int, int]]) -> list[dict[str, Any]]:
    """Every fault this module knows on *lines* (inclusive ranges) of *text*:
    ``line``, ``before``, ``after`` and the whole ``text`` with it. None for a
    text that is not Python."""
    source = text.splitlines(keepends=True)
    found: list[dict[str, Any]] = []
    before: tokenize.TokenInfo | None = None
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError, ValueError):
        return []
    for token in tokens:
        if token.type in (tokenize.COMMENT, tokenize.NL):
            continue
        new, (row, start), previous = _replacement(token, before), token.start, before
        before = token
        if new is None or not any(low <= row <= high for low, high in lines):
            continue
        if previous is not None and previous.string == "import":
            continue  # pragma: no cover - ``from x import *``
        line = source[row - 1]
        broken = [*source]
        broken[row - 1] = line[:start] + new + line[token.end[1]:]
        candidate = "".join(broken)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                compile(candidate, "fault", "exec", dont_inherit=True)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
        found.append({"line": row, "before": token.string, "after": new, "text": candidate})
    return found


def spread(found: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """*limit* of them, evenly spaced in the order of the files and lines."""
    if len(found) <= limit:
        return found
    return [found[(2 * i + 1) * len(found) // (2 * limit)] for i in range(limit)]


def _ranges(raw: Any) -> list[tuple[int, int]]:
    return [
        (pair[0], pair[1])
        for pair in (raw if isinstance(raw, list) else [])
        if isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair)
    ]


def _candidates(
    root: str, files: list[Any], resolve: Callable[[str, str], Path | None]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The faults of every file as it is on disk, and the files left out."""
    found: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    base = Path(root).resolve()
    for entry in files:
        path = entry.get("path") if isinstance(entry, dict) else None
        target = resolve(root, path) if isinstance(path, str) else None
        if target is None or not target.is_file():
            skipped.append({"path": str(path), "reason": "not a file of the project"})
            continue
        if target.suffix != ".py":
            skipped.append({"path": str(path), "reason": "not Python"})
            continue
        data = target.read_bytes()
        if entry.get("sha256") != hashlib.sha256(data).hexdigest():
            skipped.append({"path": str(path), "reason": "not the delivered content"})
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        if not text or len(data) > MAX_FILE_BYTES:
            skipped.append({"path": str(path), "reason": "empty, too large or not UTF-8"})
            continue
        inside = target.relative_to(base).as_posix()
        found += [{"path": inside, **f} for f in faults_of(text, _ranges(entry.get("lines")))]
    return found, skipped


def _number(value: Any, default: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return min(max(int(value), 1), high)


def _ended(result: dict[str, Any]) -> dict[str, Any]:
    return {"timed_out": True} if result.get("timed_out") else {"exit_code": result.get("exit_code")}


def plant(data: dict[str, Any], resolve: Callable[[str, str], Path | None]) -> dict[str, Any]:
    """The reply to a request: ``control``, ``faults``, ``possible``,
    ``not_run``, ``skipped`` and the ``sandbox`` applied, or ``error``."""
    root, command = data["workspace_root"], data["command"]
    refused = command_policy.refusal(command, data.get("command_policy"))
    if refused:
        return {"error": refused}
    if not Path(root).is_dir():
        return {"error": "the project folder is not on this machine"}
    try:
        mode = sandbox.normalize(data.get("sandbox"))["mode"]
    except sandbox.SandboxUnavailable as exc:
        return {"error": f"sandbox unavailable: {exc}"}
    if mode == "host":
        return {"error": "faults are planted only in a sandbox (container or bwrap), never on the host"}
    found, skipped = _candidates(root, data["files"], resolve)
    reply: dict[str, Any] = {"possible": len(found), "skipped": skipped, "faults": [], "not_run": 0}
    if not found:
        return reply
    chosen = spread(found, _number(data.get("max_faults"), 8, MAX_FAULTS))
    deadline = time.monotonic() + _number(data.get("total_seconds"), 300, MAX_SECONDS)
    single = shell_exec.bounded_timeout(data.get("timeout_seconds"))

    def left(bound: float) -> int:
        return int(min(bound, deadline - time.monotonic()))

    with tempfile.TemporaryDirectory(prefix="fabrique-fault-") as folder:
        faulty = Path(folder) / "fault.py"
        try:
            started = time.monotonic()
            control = sandbox.run_sandboxed(command, root, data.get("sandbox"), max(left(single), 1))
            took = time.monotonic() - started
            reply["control"] = _ended(control)
            reply["sandbox"] = control["sandbox"]
            if control.get("exit_code") != 0:
                return reply
            bound = min(single, max(MIN_RUN_SECONDS, took * SLOWER))
            for index, fault in enumerate(chosen):
                seconds = left(bound)
                if seconds < min(bound, took + 1):
                    reply["not_run"] = len(chosen) - index
                    break
                faulty.write_text(fault["text"], encoding="utf-8", newline="")
                os.chmod(faulty, 0o644)
                os.chmod(folder, 0o755)
                inside = f"{sandbox.CONTAINER_WORKDIR}/{fault['path']}"
                run = sandbox.run_sandboxed(
                    command, root, data.get("sandbox"), seconds, over=[(str(faulty), inside)]
                )
                shown = {k: fault[k] for k in ("path", "line", "before", "after")}
                reply["faults"].append({**shown, **_ended(run)})
        except sandbox.SandboxUnavailable as exc:
            return {"error": f"sandbox unavailable: {exc}"}
    return reply


async def handle_faults(nc, msg, reply, request_body, resolve_target_path) -> None:
    """``workspace.faults`` → ``plant``'s reply, or ``{"error": {status, message}}``."""
    data = request_body(msg)
    if not (
        isinstance(data.get("workspace_root"), str)
        and isinstance(data.get("command"), str)
        and data["command"].strip()
        and isinstance(data.get("files"), list)
    ):
        body: dict[str, Any] = {"error": "workspace_root, command and files are required"}
    else:
        body = await asyncio.to_thread(plant, data, resolve_target_path)
    if isinstance(body.get("error"), str):
        logger.warning("No fault planted: %s", body["error"])
        body = {"error": {"status": 422, "message": body["error"]}}
    await reply(nc, msg, body)
