"""Host-mode processes the daemon starts: a scrubbed environment, a tree of their own, killed with the daemon.

A ``host`` run (``sandbox.mode: host``) is agent-written code on the person's
machine with no isolation, so three things are held here (issue #900):

- **The environment.** A child never inherits the daemon's own settings
  (``NATS_*``, ``FABRIQUE_*`` and the names in ``DAEMON_NAMES``: the bus
  credentials, the nkey and TLS key paths), any name that looks like a
  credential (``SENSITIVE_ENV``) or a value carrying a URL's user and password.
  ``FABRIQUE_HOST_ENV_ALLOW`` names variables a project needs passed anyway
  (an assistant CLI's key, say); the daemon's own are never passed. Git's
  configuration in the environment (``GIT_CONFIG_COUNT`` and its keys) goes
  as one setting. A host run's ``sandbox.env`` still says ``inherited`` (the
  wire is unchanged): inherited through this scrub. Names are
  compared upper-cased: Windows names are case-insensitive. This removes the
  ambient leak, not the host's files: host mode is not a sandbox.
- **The process tree.** Each run is a session of its own on POSIX and a
  kill-on-close Job Object on Windows (``win_job``). A run ends when its
  process exits, not when its pipes close, so ``server &`` no longer holds
  the reply until the timeout; at the timeout, and once the shell has exited,
  the whole tree is killed, so nothing it started outlives it.
- **The daemon's own exit.** Every live run is tracked; SIGTERM, SIGINT and
  SIGHUP (SIGBREAK on Windows) and ``atexit`` kill each tracked tree before
  the daemon goes, and no run starts after that. A recorded PID is never
  killed at the next start: a reused PID would be someone else's process.

Ported in part from DeepSeek Harness (MIT, Copyright (c) 2026 DeepSeek):
``SENSITIVE_ENV_PATTERN`` and the prefix scrub of ``scrubbedParentEnv``
(``packages/subprocess/subprocess/src/index.ts``); completion on process exit
with a bounded drain (``2026-09-23-bounded-pnpm-runs``); a synchronous kill
of every live tree on host exit (``2026-08-11-synchronous-subprocess-exit-cleanup``);
never terminating a recorded PID (``2026-09-24-exited-holder-lock-takeover``).
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Mapping
from typing import Any, Optional

import run_logs
import sandbox
import win_job

logger = logging.getLogger("fabrique-daemon.host")

IS_WINDOWS = os.name == "nt"
ALLOW_ENV = "FABRIQUE_HOST_ENV_ALLOW"
# DeepSeek Harness's pattern, with two spellings it does not catch.
SENSITIVE_ENV = re.compile(r"KEY|PASSWORD|PASSWD|SECRET|TOKEN|CREDENTIAL", re.IGNORECASE)
DAEMON_PREFIXES = ("NATS_", "FABRIQUE_")
# The daemon's settings without a prefix, and the agent of the person's SSH keys.
DAEMON_NAMES = frozenset({"WORKSPACE_ROOT", "FORGE_POLICY_MAX", "CONSOLE_ASSISTANT_COMMANDS", "SSH_AUTH_SOCK"})
_URL_CREDENTIALS = re.compile(r"://[^/\s@:]+:[^/\s@]+@")
# Git's configuration passed in the environment (``GIT_CONFIG_COUNT`` with its
# numbered ``GIT_CONFIG_KEY_<n>`` / ``GIT_CONFIG_VALUE_<n>``, and what ``git -c``
# leaves in ``GIT_CONFIG_PARAMETERS``) is one setting: it may carry an
# ``http.extraHeader`` with a token, and a count without its keys breaks every
# git command. Withheld whole, or passed whole when the allow-list names
# ``GIT_CONFIG_COUNT``.
_GIT_CONFIG = re.compile(r"GIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)")
# How long the pipes may drain after the process exited and its tree was killed.
DRAIN_SECONDS = 2.0

_live: dict[int, tuple[subprocess.Popen, Optional[int]]] = {}
_lock = threading.RLock()  # Re-entrant: a signal handler may run while the main thread holds it.
_closing = False


def _daemon_own(name: str) -> bool:
    return name.startswith(DAEMON_PREFIXES) or name in DAEMON_NAMES


def allowed_names(environ: Mapping[str, str] = os.environ) -> frozenset[str]:
    """The names ``FABRIQUE_HOST_ENV_ALLOW`` lists, upper-cased, the daemon's own left out."""
    names = {n.strip().upper() for n in (environ.get(ALLOW_ENV) or "").split(",")}
    return frozenset(n for n in names if n and not _daemon_own(n))


def withheld(name: str, value: str, allowed: frozenset[str]) -> bool:
    """Whether *name* stays out of a host child's environment."""
    upper = name.upper()
    if _daemon_own(upper):
        return True
    if _GIT_CONFIG.fullmatch(upper):
        return "GIT_CONFIG_COUNT" not in allowed
    if upper in allowed:
        return False
    return bool(SENSITIVE_ENV.search(upper) or _URL_CREDENTIALS.search(value or ""))


def scrubbed_env(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """*environ* without what a host child must not inherit (the module's docstring)."""
    allowed = allowed_names(environ)
    return {k: v for k, v in environ.items() if not withheld(k, v, allowed)}


def start(argv: list[str], cwd: Optional[str], env: Optional[dict[str, str]], **pipes: Any) -> tuple[subprocess.Popen, Optional[int]]:
    """``(process, job)``: *argv* in a tree of its own, tracked until ``forget``.

    *pipes* are ``stdout`` / ``stderr`` as ``subprocess.Popen`` takes them.
    Raises ``OSError`` once the daemon is stopping."""
    with _lock:
        if _closing:
            raise OSError("the daemon is stopping")
        process = subprocess.Popen(  # noqa: S603 - the caller's argv; a shell only when the caller built one.
            argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            start_new_session=not IS_WINDOWS, creationflags=win_job.creationflags(), **pipes,
        )
        # Windows: contained in a kill-on-close job before it may start anything.
        job = win_job.contain(process)
        _live[process.pid] = (process, job)
    return process, job


def kill(process: subprocess.Popen, job: Optional[int]) -> None:
    """Kill *process*'s whole tree: its job on Windows, else its process group."""
    if not win_job.terminate(job):
        sandbox.kill_tree(process)


def forget(process: subprocess.Popen) -> Optional[tuple[subprocess.Popen, Optional[int]]]:
    """Stop tracking *process*; its entry, or ``None`` when ``kill_all`` already took it
    (a job's handle is closed once, never twice)."""
    with _lock:
        return _live.pop(process.pid, None)


def kill_all() -> int:
    """Kill every live tree this daemon started, and start no other; how many."""
    global _closing
    with _lock:
        _closing = True
        live = list(_live.values())
        _live.clear()
    for process, job in live:
        try:
            kill(process, job)
        except Exception:  # One tree that cannot be killed must not spare the others.
            logger.warning("Could not kill process tree %s", process.pid, exc_info=True)
    return len(live)


def _on_signal(signum: int, _frame: Any) -> None:
    killed = kill_all()
    if killed:
        logger.warning("Signal %s: killed %d process tree(s) the daemon started.", signum, killed)
    if signum == signal.SIGINT:
        raise KeyboardInterrupt
    raise SystemExit(128 + signum)


def install_exit_handlers() -> None:
    """Kill the daemon's live trees when it is told to stop or exits (main thread only)."""
    atexit.register(kill_all)
    for name in ("SIGTERM", "SIGINT", "SIGHUP", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is not None:
            signal.signal(number, _on_signal)


class _Drain:
    """The last ``limit`` bytes of a stream, read by a thread; with a *spool*,
    every byte up to its cap too (``run_logs``)."""

    def __init__(self, stream: Any, limit: int, spool: Optional[run_logs.Spool]) -> None:
        self.data, self.total, self.spool, self._limit = bytearray(), 0, spool, limit
        self._thread = threading.Thread(target=self._read, args=(stream,), daemon=True)
        self._thread.start()

    def _read(self, stream: Any) -> None:
        for chunk in iter(lambda: stream.read(65536), b""):
            self.total += len(chunk)
            if self.spool is not None:
                self.spool.write(chunk)
            self.data += chunk
            if len(self.data) > self._limit:
                del self.data[: len(self.data) - self._limit]

    def text(self) -> str:
        # A grandchild that left the tree may hold the pipe: the drain is bounded.
        self._thread.join(timeout=DRAIN_SECONDS)
        return bytes(self.data).decode("utf-8", errors="replace")


def _exited(process: subprocess.Popen, timeout: float) -> bool:
    """Whether *process* exited within *timeout*, leaving it unreaped on POSIX
    (``waitid`` with ``WNOWAIT``) so its group is killed before its PID is free."""
    if IS_WINDOWS or not hasattr(os, "waitid"):
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return True
    deadline, pause = time.monotonic() + timeout, 0.005
    while True:
        try:
            if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                return True
        except ChildProcessError:  # Reaped already: it exited.
            return True
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(pause, left))
        pause = min(pause * 2, 0.05)


def run(
    argv: list[str], timeout: float, cwd: Optional[str] = None, env: Optional[dict[str, str]] = None,
    keep_full: bool = False,
) -> dict[str, Any]:
    """*argv* in a tree of its own, ended at its process's exit or at *timeout*.

    The result has ``sandbox.run_bounded``'s shape: ``exit_code`` (``None``
    when killed at the timeout), the last ``sandbox.MAX_OUTPUT_BYTES`` of
    ``stdout`` and ``stderr``, ``timed_out``, ``output_truncated`` and, with
    *keep_full*, each stream whole up to the full log's cap (``run_logs.KEY``).
    Whatever the shell left running is killed once it exits."""
    process, job = start(argv, cwd, env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = _Drain(process.stdout, sandbox.MAX_OUTPUT_BYTES, run_logs.Spool() if keep_full else None)
    err = _Drain(process.stderr, sandbox.MAX_OUTPUT_BYTES, run_logs.Spool() if keep_full else None)
    timed_out = True
    try:
        timed_out = not _exited(process, timeout)
    finally:
        # The leader is not reaped yet: its PID, and so its group's, cannot be reused.
        if forget(process) is not None:
            kill(process, job)
        process.wait()
    result = {
        "exit_code": None if timed_out else process.returncode,
        "stdout": out.text(),
        "stderr": err.text(),
        "timed_out": timed_out,
        "output_truncated": out.total > sandbox.MAX_OUTPUT_BYTES or err.total > sandbox.MAX_OUTPUT_BYTES,
    }
    run_logs.keep(result, "stdout", out.spool)
    run_logs.keep(result, "stderr", err.spool)
    return result
