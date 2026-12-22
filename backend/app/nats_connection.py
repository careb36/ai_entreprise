"""
The backend's NATS connection as it goes: its state, and what is logged of it.

The library reconnects by itself, replays the subscriptions, and the durable
consumers' next fetch goes out on the new connection. ``ConnectionWatch``
gives it the option to do so for as long as the process lives and the
callbacks that log each change and keep ``state``, which ``/health`` and
``/health/deep`` report (``NATSClient.state``).
"""

import time
from typing import Any

import nats_auth
from logging_config import setup_logger

logger = setup_logger("fabrique-nats")

CONNECTING = "connecting"  # no connection yet
CONNECTED = "connected"
DISCONNECTED = "disconnected"  # lost; the library is reconnecting
CLOSED = "closed"  # ended for good: by ``NATSClient.close``, or by the server

# A lost broker is tried again for ever, as the daemon does
# (``vscode-daemon/nats_connect.py``): nats-py's default gives up after 60
# attempts and closes the connection for good. The option also governs the
# first connection: ``nats.connect`` then waits for the broker, and does not raise.
RECONNECT_FOREVER = -1
RECONNECT_WAIT_SECONDS = 2
# The library reports the same error on every attempt; it is logged once in this.
ERROR_LOG_INTERVAL_SECONDS = 60.0


class ConnectionWatch:
    """The state of one ``NATSClient``'s connection, kept by its callbacks."""

    def __init__(self, url: str):
        self.url = nats_auth.safe_url(url)
        self.state = CONNECTING
        # Set by ``NATSClient.close``: what follows is the shutdown's own.
        self.closing = False
        self._last_error: tuple[str, float] | None = None

    def options(self) -> dict[str, Any]:
        """Keyword arguments for ``nats.connect``."""
        return {
            "max_reconnect_attempts": RECONNECT_FOREVER,
            "reconnect_time_wait": RECONNECT_WAIT_SECONDS,
            "disconnected_cb": self.on_disconnected,
            "reconnected_cb": self.on_reconnected,
            "closed_cb": self.on_closed,
            "error_cb": self.on_error,
        }

    def connected(self) -> None:
        self.state = CONNECTED
        self._last_error = None

    async def on_disconnected(self) -> None:
        if self.closing:
            return
        self.state = DISCONNECTED
        logger.warning(
            "NATS disconnected from %s: agents wait; reconnecting until it answers",
            self.url,
        )

    async def on_reconnected(self) -> None:
        self.connected()
        logger.info(
            "NATS reconnected to %s: subscriptions and consumers resume", self.url
        )

    async def on_closed(self) -> None:
        self.state = CLOSED
        if not self.closing:
            logger.error(
                "The NATS connection to %s was closed for good: agents are "
                "stopped until the backend restarts",
                self.url,
            )

    async def on_error(self, error: Exception) -> None:
        """Log a connection error; one that repeats, once a minute."""
        message = f"{type(error).__name__}: {error}"
        now = time.monotonic()
        if self._last_error is not None:
            last, at = self._last_error
            if last == message and now - at < ERROR_LOG_INTERVAL_SECONDS:
                return
        self._last_error = (message, now)
        logger.warning("NATS at %s (%s): %s", self.url, self.state, message)
