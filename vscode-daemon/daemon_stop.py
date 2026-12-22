"""How the daemon stops: what it runs is ended, what it owes is answered, the bus is left.

The first SIGTERM, SIGINT or SIGHUP (SIGBREAK on Windows) ends every process
tree and container at once (``exit_cleanup``) and then lets ``daemon.main``
finish while its event loop and its connection still work: the requests in
flight reply (a run cut short says the daemon is stopping, never an exit
code), a queued delivery being written reports its result, and the connection
drains. A second signal leaves at once.

Raising ``SystemExit`` from the signal handler instead, as before, made
asyncio cancel every task first, the connection's reader and the request
handlers included, so nothing in flight could reply.

The pull subscription of the queued deliveries is left before the drain
(``leave``): nats-py's ``fetch`` takes a stale status message off the
subscription's queue without marking it done (``_fetch_one``, 2.17.0), and
the drain then waits for that queue until its 30 s timeout. A delivery not
acknowledged stays in the stream and is delivered again.

What is still waited for: a request that works on files or runs git ends on
its own, bounded by ``STOP_SECONDS`` for its reply and by git's own timeouts
for the process.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from typing import Any, Optional

import host_process
from nats.errors import Error as NATSError

logger = logging.getLogger("fabrique-daemon")

# For everything owed to the bus together: nats-py's own default for a drain.
STOP_SECONDS = 30.0
_POLL_SECONDS = 0.05


async def leave(psub: Any) -> None:
    """Unsubscribe a pull subscription, whatever state the connection is in."""
    try:
        await psub.unsubscribe()
    except (NATSError, OSError) as exc:  # Closed or lost: there is nothing left to leave.
        logger.debug("The deliveries' subscription was already gone (%s)", exc)


class Stop:
    """One daemon's stop, created inside its running loop, which takes the signals over."""

    def __init__(self) -> None:
        self.signum: Optional[int] = None
        self.delivering = asyncio.Lock()  # Held while a queued delivery is written and reported.
        self._asked = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        host_process.on_signals(self._on_signal)

    def _on_signal(self, signum: int, frame: Any) -> None:
        if self.signum is not None:
            host_process.on_signal(signum, frame)  # Asked twice: raises.
        self.signum = signum
        self._loop.call_soon_threadsafe(self._asked.set)
        host_process.killed_by(signum)

    async def wait(self) -> int:
        """Until a signal asks to stop; the process's exit status."""
        await self._asked.wait()
        return 0 if self.signum == signal.SIGINT else 128 + int(self.signum or 0)

    async def finish(self, nc: Any, consumer: asyncio.Task, heartbeat: asyncio.Task) -> None:
        """Answer what is in flight and leave the bus, within ``STOP_SECONDS``."""
        host_process.kill_all()  # Also when no signal brought us here.
        began = time.monotonic()
        heartbeat.cancel()
        try:
            await asyncio.wait_for(self.delivering.acquire(), STOP_SECONDS)
        except asyncio.TimeoutError:
            logger.warning("A queued delivery is still being written; it will be reported by the next daemon.")
        await _ended(consumer, heartbeat)
        await drain(nc, max(1.0, STOP_SECONDS - (time.monotonic() - began)))
        logger.info("Left NATS in %.1fs.", time.monotonic() - began)


async def _ended(*tasks: asyncio.Task) -> None:
    """Cancel *tasks* until each has ended, a few times at most: before Python
    3.12 ``asyncio.wait_for`` drops a cancellation that arrives together with
    its result, here a fetch cancelled as a message comes in."""
    for _ in range(10):
        left = {task for task in tasks if not task.done()}
        if not left:
            return
        for task in left:
            task.cancel()
        await asyncio.wait(left, timeout=0.2)
    logger.warning("A background task did not end when it was cancelled.")


async def drain(nc: Any, seconds: float) -> None:
    """Drain *nc*: requests in flight reply first. Bounded by *seconds*, and
    given up as soon as the broker is gone, when no reply can be sent."""
    if not nc.is_connected:
        logger.info("NATS is not connected: nothing to drain.")
        await _close(nc)
        return
    draining = asyncio.ensure_future(nc.drain())
    deadline = time.monotonic() + seconds
    while not draining.done() and time.monotonic() < deadline and not nc.is_closed:
        await asyncio.wait({draining}, timeout=_POLL_SECONDS)
    # A closed connection is either the drain's last step or the broker's loss.
    await asyncio.wait({draining}, timeout=1)
    if not draining.done():
        logger.warning("Requests were still running after %.0fs: their replies are lost.", seconds)
        draining.cancel()
        await asyncio.wait({draining}, timeout=1)
    elif not draining.cancelled() and draining.exception() is not None:
        logger.warning("The connection to NATS ended while draining (%s)", draining.exception())
    await _close(nc)


async def _close(nc: Any) -> None:
    if nc.is_closed:
        return
    try:
        await asyncio.wait_for(nc.close(), 3)
    except (NATSError, OSError, asyncio.TimeoutError) as exc:
        logger.warning("The connection to NATS did not close cleanly (%s)", exc)
