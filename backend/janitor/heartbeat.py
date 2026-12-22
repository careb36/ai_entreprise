"""What the janitor's last cycle did, for the container's healthcheck (issue #962).

The janitor sleeps for a day between cycles and logs its failures, so a
running process says nothing about the maintenance. ``main.py`` records each
cycle's start and end in a small file; ``python heartbeat.py`` (the
healthcheck) reads it and exits 1, with the reason, when the last cycle
failed, when one has run for longer than ``MAX_CYCLE_SECONDS``, or when the
next one is overdue.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

PATH = Path(tempfile.gettempdir()) / "fabrique-janitor-heartbeat.json"
MAX_CYCLE_SECONDS = 6 * 3600
OVERDUE_MARGIN_SECONDS = 600
DEFAULT_INTERVAL_SECONDS = 86400
# After a reboot Docker starts every container at once, Postgres included.
RETRY_SECONDS = 300


def interval_seconds() -> int:
    """The time between two cycles (``JANITOR_INTERVAL_SECONDS``)."""
    return int(os.getenv("JANITOR_INTERVAL_SECONDS", str(DEFAULT_INTERVAL_SECONDS)))


def pause_seconds(ok: bool) -> int:
    """How long to wait after a cycle: a failed one is tried again soon."""
    interval = interval_seconds()
    return interval if ok else min(interval, RETRY_SECONDS)


def _write(state: dict, path: Path) -> None:
    # Replaced whole: the healthcheck never reads half a file.
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(state))
    partial.replace(path)


def started(path: Path = PATH, now: float | None = None) -> None:
    _write({"started": time.time() if now is None else now}, path)


def finished(ok: bool, path: Path = PATH, now: float | None = None) -> None:
    _write({"finished": time.time() if now is None else now, "ok": ok}, path)


def problem(
    path: Path = PATH, now: float | None = None, interval: int | None = None
) -> str | None:
    """Why the janitor is unhealthy, or ``None``."""
    now = time.time() if now is None else now
    interval = interval_seconds() if interval is None else interval
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        return f"no cycle recorded: {exc}"
    if "started" in state:
        if now - state["started"] > MAX_CYCLE_SECONDS:
            return f"a cycle has run for more than {MAX_CYCLE_SECONDS} s"
        return None
    if not state.get("ok"):
        return "the last cycle failed; its error is in the janitor's log"
    if now - state["finished"] > interval + OVERDUE_MARGIN_SECONDS:
        return "the next cycle is overdue"
    return None


if __name__ == "__main__":
    reason = problem()
    print(reason or "healthy")
    sys.exit(1 if reason else 0)
