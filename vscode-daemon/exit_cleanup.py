"""What the daemon started and has not ended yet: killed when the daemon stops.

One registry for every process tree and every container a request started
(issues #900 and #927): host runs (``host_process``), the sandbox's runtime
clients and bubblewrap (``sandbox.run_bounded``), the application check, the
stack image's build and a landing. ``kill_all`` runs on SIGTERM, SIGINT and
SIGHUP (SIGBREAK on Windows), when ``daemon.main`` ends for any other reason,
and at interpreter exit; after it nothing else starts.

Killing the runtime's client is not enough for a container: the container
belongs to the runtime, not to the client. So each one is registered by the
name the daemon gave it before its launch, and removed with ``rm -f`` once
its client is gone (a client that was still creating it never starts it).

A run cut short here has no result of its own: whoever waits for it gets
``Stopping``, a ``SandboxUnavailable``, so the reply says the daemon stopped
and never presents the kill as the command's own exit code.

``sandbox.py`` knows this module only as its ``tracker``, set below: the
bench's grading imports ``sandbox.py`` without the daemon and runs untracked.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from typing import Any, Optional

import sandbox
import win_job

logger = logging.getLogger("fabrique-daemon.exit")

# How long the daemon's exit waits for the runtime to remove its containers.
REMOVE_SECONDS = 10.0

_live: dict[int, tuple[subprocess.Popen, Optional[int]]] = {}
_containers: dict[str, str] = {}  # name -> runtime
_lock = threading.RLock()  # Re-entrant: a signal handler may run while the main thread holds it.
_closing = False
_removed = threading.Event()  # The exit's removal of the containers is over.


class Stopping(sandbox.SandboxUnavailable, OSError):
    """The daemon is stopping: nothing starts, and what ran was cut short."""

    def __init__(self, message: str = "the daemon is stopping: the command did not finish") -> None:
        super().__init__(message)


def _refuse_when_closing() -> None:
    if _closing:
        raise Stopping("the daemon is stopping: nothing else is started")


def popen(argv: list[str], *, contained: bool = False, **options: Any) -> subprocess.Popen:
    """``subprocess.Popen``, tracked until ``forget`` or ``finished``: on POSIX
    in a session of its own, so the exit's kill reaches what it started too
    (``docker build`` runs a plugin). With *contained* the process is in a
    kill-on-close job on Windows (``job``)."""
    if os.name != "nt":
        options["start_new_session"] = True
    with _lock:
        _refuse_when_closing()
        process = subprocess.Popen(argv, **options)  # noqa: S603 - the caller's argv.
        _live[process.pid] = (process, win_job.contain(process) if contained else None)
    return process


def job(process: subprocess.Popen) -> Optional[int]:
    with _lock:
        return _live.get(process.pid, (process, None))[1]


def forget(process: subprocess.Popen) -> Optional[tuple[subprocess.Popen, Optional[int]]]:
    """Stop tracking *process*; its entry, or ``None`` when ``kill_all`` already took it
    (a job's handle is closed once, never twice)."""
    with _lock:
        return _live.pop(process.pid, None)


def finished(process: subprocess.Popen) -> None:
    """Stop tracking *process*, which ended; raises ``Stopping`` when ``kill_all`` ended it."""
    if forget(process) is None:
        raise Stopping()


def call(argv: list[str], timeout: float, **options: Any) -> subprocess.CompletedProcess:
    """``subprocess.run(argv, capture_output=True, timeout=timeout)``, tracked."""
    given = options.pop("input", None)
    process = popen(
        argv, stdin=subprocess.DEVNULL if given is None else subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options,
    )
    with process:  # Closes the pipes, whoever else still holds them.
        try:
            out, err = process.communicate(given, timeout=timeout)
        except BaseException:  # As subprocess.run: killed at the timeout, then raised.
            sandbox.kill_tree(process)
            forget(process)
            raise
    finished(process)
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def container(runtime: str, name: str) -> None:
    """Remove container *name* at the daemon's exit; called before its launch."""
    with _lock:
        _refuse_when_closing()
        _containers[name] = runtime


def release(name: str) -> bool:
    """Stop tracking container *name*; ``False`` when ``kill_all`` already took
    it, once its removal is over: what the caller checks next (the folder's
    ``.git``, ``git_boundary.during``) must not run beside a live container."""
    with _lock:
        if _containers.pop(name, None) is not None:
            return True
    _removed.wait(timeout=REMOVE_SECONDS + 1)
    return False


def kill(process: subprocess.Popen, job: Optional[int]) -> None:
    """Kill *process*'s whole tree: its job on Windows, else its process group."""
    if not win_job.terminate(job):
        sandbox.kill_tree(process)


def _remove_containers() -> int:
    """``rm -f`` every tracked container, all at once, within ``REMOVE_SECONDS``."""
    removals = []
    while True:
        with _lock:
            if not _containers:
                break
            name, runtime = _containers.popitem()
        try:
            # A session of its own: a second Ctrl-C does not interrupt the removal.
            removals.append((name, subprocess.Popen(  # noqa: S603 - fixed argv, no shell.
                [runtime, "rm", "-f", name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=os.name != "nt",
            )))
        except OSError as exc:
            logger.warning("Could not remove container %s: %s", name, exc)
    deadline = time.monotonic() + REMOVE_SECONDS
    for name, removal in removals:
        try:
            if removal.wait(timeout=max(0.0, deadline - time.monotonic())) != 0:
                logger.info("The runtime did not remove container %s (it may never have been created).", name)
        except subprocess.TimeoutExpired:
            removal.kill()
            logger.warning("The runtime did not remove container %s within %gs; it may still be running.", name, REMOVE_SECONDS)
    return len(removals)


def kill_all() -> int:
    """Kill every live tree and remove every live container this daemon
    started, and start no other; how many. Each leaves the registry as it is
    ended, so a call interrupted by a second signal is finished by the next."""
    global _closing
    killed = 0
    while True:
        with _lock:
            _closing = True
            if not _live:
                break
            _, (process, held) = _live.popitem()
        killed += 1
        try:
            kill(process, held)
        except Exception:  # One tree that cannot be killed must not spare the others.
            logger.warning("Could not kill process tree %s", process.pid, exc_info=True)
    try:
        return killed + _remove_containers()
    finally:
        _removed.set()


sandbox.tracker = sys.modules[__name__]
