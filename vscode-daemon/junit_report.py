"""A test report at a path the daemon names, read back by the daemon (issue #781).

The sprint integration judged its suite by the exit status alone, so a test
that already failed at the base blocked every resolution, and a new failure
could hide behind an old one. Comparing failing tests needs their ids, and a
suite's free-form output has no reliable shape: reading names from it would be
a guess. With ``test_report: {"format": "junit"}`` on ``workspace.execute``
(feature ``test_report``, PROTOCOL.md §5.15) the daemon asks pytest for a
JUnit XML report at a path it chose, reads the file itself after the run and
sends its bytes; the backend decodes, hashes and parses them
(``backend/app/services/release/suite_report.py``). Nobody hands the report
over: an agent cannot name the path or send the file.

- **The path.** ``.fabrique-junit-<random>.xml`` at the top of the folder the
  command runs in, which did not exist before the run; inside a container or
  bubblewrap that folder is ``/workspace``. The command runs after
  ``export PYTEST_ADDOPTS="${PYTEST_ADDOPTS:-}" --junitxml=<path>`` (pytest
  reads that variable after its ini file's ``addopts`` and before the command
  line, so a ``--junitxml`` the command gives itself wins and no report comes
  back, never a wrong one). The command policy saw the command as sent.
- **Where it is offered.** A POSIX shell only: always in a container or
  bubblewrap (``/bin/sh``); on the host only when the shell is ``sh``,
  ``bash``, ``zsh``, ``dash``, ``ash`` or ``ksh`` (not ``cmd.exe``,
  PowerShell or ``fish``). Never for a declared program (§5.12). Otherwise
  the command runs unchanged and ``test_report`` says why (``unsupported``).
- **Reading it.** Not followed if it is a link or not a regular file
  (``O_NOFOLLOW`` and ``fstat``), at most ``MAX_REPORT_BYTES``, compressed
  (gzip) and sent base64 only when the compressed bytes are at most
  ``MAX_SENT_BYTES``; the file is removed in every case. The daemon never
  parses it and never sends a hash of it.

The report is written by the project's own test process, as the exit status
is: a ``conftest.py`` can rewrite either. The backend therefore excuses a
failure only when the same id failed at the base, never one the sprint's own
files define (``suite_baseline.py``).
"""

from __future__ import annotations

import base64
import gzip
import os
import shlex
import stat
import uuid
from typing import Any, Callable, Dict, Optional, Tuple

FORMAT = "junit"
MAX_REPORT_BYTES = 16 * 1024 * 1024
MAX_SENT_BYTES = 256 * 1024
POSIX_SHELLS = ("sh", "bash", "zsh", "dash", "ash", "ksh")
PREFIX = ".fabrique-junit-"

READ, MISSING, NOT_REGULAR, TOO_LARGE, UNSUPPORTED = (
    "read", "missing", "not_regular", "too_large", "unsupported",
)


def _note(state: str, reason: str) -> Dict[str, Any]:
    return {"format": FORMAT, "state": state, "reason": reason}


def plan(request: Any, cwd: str, sandbox_request: Any) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, Any]]]:
    """``(spec, None)`` with the report's path on this machine and in the
    run, or ``(None, note)`` saying why no report is asked for."""
    if not isinstance(request, dict) or request.get("format") != FORMAT:
        return None, _note(UNSUPPORTED, "only {\"format\": \"junit\"} is understood")
    import sandbox
    import shell_exec

    try:
        box = sandbox.normalize(sandbox_request if sandbox_request is not None else {"mode": "host"})
    except sandbox.SandboxUnavailable as exc:
        return None, _note(UNSUPPORTED, f"the sandbox cannot run: {exc}")
    if box["purpose"] == sandbox.PROGRAM:
        return None, _note(UNSUPPORTED, "a declared program writes no test report")
    name = f"{PREFIX}{uuid.uuid4().hex}.xml"
    here = os.path.join(os.path.abspath(cwd), name)
    if box["mode"] == "host":
        shell = os.path.basename(shell_exec.build_shell_command("")[0]).lower()
        if shell_exec.IS_WINDOWS or shell not in POSIX_SHELLS:
            return None, _note(UNSUPPORTED, f"the host runs commands through {shell}, not a POSIX shell")
        return {"path": here, "in_run": here}, None
    return {"path": here, "in_run": f"{sandbox.CONTAINER_WORKDIR}/{name}"}, None


def wrap(command: str, spec: Dict[str, str]) -> str:
    """*command* after the line that sets pytest's report path."""
    option = " --junitxml=" + shlex.quote(spec["in_run"])
    return f'export PYTEST_ADDOPTS="${{PYTEST_ADDOPTS:-}}"{shlex.quote(option)}\n{command}'


def _remove(path: str) -> None:
    try:
        os.unlink(path)  # A link itself, never its target.
    except FileNotFoundError:
        pass
    except OSError:
        pass  # A folder of that name: left as it is, and reported not regular.


def collect(spec: Dict[str, str]) -> Dict[str, Any]:
    """What the run left at the report's path, then the file removed."""
    path = spec["path"]
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            return _note(MISSING, "the run wrote no report at the path the daemon named")
        except OSError:
            return _note(NOT_REGULAR, "the report's path is a link or cannot be opened")
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                return _note(NOT_REGULAR, "the report's path is not a regular file")
            data = handle.read(MAX_REPORT_BYTES + 1)
        if len(data) > MAX_REPORT_BYTES:
            return _note(TOO_LARGE, f"the report is over {MAX_REPORT_BYTES} bytes")
        packed = gzip.compress(data, compresslevel=6, mtime=0)
        if len(packed) > MAX_SENT_BYTES:
            return _note(TOO_LARGE, f"the report compressed is over {MAX_SENT_BYTES} bytes")
        return {
            "format": FORMAT,
            "state": READ,
            "bytes": len(data),
            "content_gz_b64": base64.b64encode(packed).decode("ascii"),
        }
    finally:
        _remove(path)


def around(request: Any, command: str, cwd: str, sandbox_request: Any,
           run: Callable[[str], Dict[str, Any]]) -> Dict[str, Any]:
    """``run(command)`` asking for a report when it can; the reply carries ``test_report``."""
    spec, note = plan(request, cwd, sandbox_request)
    if spec is None:
        result = run(command)
        result["test_report"] = note
        return result
    _remove(spec["path"])  # Never a file that was there before the run.
    try:
        result = run(wrap(command, spec))
    except BaseException:
        _remove(spec["path"])
        raise
    result["test_report"] = collect(spec)
    return result
