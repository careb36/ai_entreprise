"""The background workers' own thread and event loop (docs/design/worker-process-role.md, issue #1001).

The workers read and write the database between awaits, with synchronous
sessions. On the API's event loop one query that waited (a locked table, a
Postgres that stopped answering) held every request, ``/health/live``
included. Here the workers have a loop of their own, whether they share the
process with the API or have one to themselves: what blocks it delays the
workers only, and ``health`` says so.

What crosses the two loops goes through the database or NATS. An asyncio
object belongs to the loop that created it, so this loop has its own NATS
connection (``state.nats_client``) and its own default executor: long model
calls no longer take the threads the API's requests use.
"""

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

from logging_config import logger
from metrics import WORKER_LOOP_LAG

BEAT_SECONDS = 1.0
# A loop that has not turned for this long is reported as stalled.
STALLED_SECONDS = 15.0
# Shutdown waits this long for the workers; a thread held by the database is
# then left to the end of the process.
STOP_SECONDS = 10.0

RUNNING = "running"
STALLED = "stalled"
STOPPED = "stopped"
# The state an API process with no workers reports.
ELSEWHERE = "elsewhere"


class WorkerRuntime:
    """One thread running one event loop: *begin* starts the workers on it,
    *end* stops them. ``state`` holds what ``app.state`` holds for the API."""

    def __init__(
        self,
        begin: Callable[["WorkerRuntime"], Awaitable[None]],
        end: Callable[["WorkerRuntime"], Awaitable[None]],
        *,
        with_api: bool,
    ) -> None:
        self.state: Any = SimpleNamespace(
            nats_client=None,
            nats_state="connecting",
            nats_workers_started=False,
            jetstream=False,
        )
        # Whether the API shares the process (and observes the daemon for both).
        self.with_api = with_api
        self._begin, self._end = begin, end
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._ready = threading.Event()
        self._beat = time.monotonic()
        # A daemon thread: the interpreter does not wait for a loop that is blocked.
        self._thread = threading.Thread(
            target=self._run, name="background-workers", daemon=True
        )

    def start(self) -> None:
        self._beat = time.monotonic()
        self._thread.start()
        self._ready.wait()
        WORKER_LOOP_LAG.set_function(self.lag)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            main = loop.create_task(self._main())
            loop.run_until_complete(asyncio.wait({main}))
            if not main.cancelled() and (error := main.exception()) is not None:
                logger.critical("The background workers' loop ended", exc_info=error)
        finally:
            self._ready.set()
            asyncio.set_event_loop(None)
            loop.close()

    async def _main(self) -> None:
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        beat = asyncio.create_task(self._keep_beat())
        self._ready.set()
        try:
            await self._begin(self)
            await self._stop.wait()
        finally:
            beat.cancel()
            await self._end(self)

    async def _keep_beat(self) -> None:
        while True:
            self._beat = time.monotonic()
            await asyncio.sleep(BEAT_SECONDS)

    def alive(self) -> bool:
        return self._thread.is_alive()

    def lag(self) -> float:
        """Seconds the loop is late: near 0 while it turns."""
        return max(0.0, time.monotonic() - self._beat - BEAT_SECONDS)

    def health(self) -> dict[str, Any]:
        lag = self.lag()
        if not self.alive():
            state = STOPPED
        else:
            state = STALLED if lag >= STALLED_SECONDS else RUNNING
        return {"state": state, "lag_seconds": round(lag, 1)}

    async def stop(self, timeout: float | None = None) -> bool:
        """Stop the workers and wait for them; ``False`` when they did not end in time."""
        if self.alive() and self._loop is not None and self._stop is not None:
            try:
                self._loop.call_soon_threadsafe(self._stop.set)
            except RuntimeError:  # it closed since ``alive`` was read
                logger.debug("The background workers' loop had already closed")
        wait = STOP_SECONDS if timeout is None else timeout
        await asyncio.to_thread(self._thread.join, wait)
        if self.alive():
            logger.warning(
                "The background workers did not stop in %.0fs; leaving them to the "
                "end of the process",
                wait,
            )
            return False
        return True


def health_of(state: Any) -> dict[str, Any]:
    """The workers as ``/health`` shows them, from ``app.state``."""
    runtime = getattr(state, "worker_runtime", None)
    return runtime.health() if runtime is not None else {"state": ELSEWHERE}
