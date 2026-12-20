"""One connection per MCP server for a toolbox's life (issue #934).

Before, ``mcp_client.call_tool`` opened a connection for each call: every
stdio call spawned and initialised a process, and a server that keeps state
for its session (a browser, a database transaction, a login) lost it between
calls. ``Connections`` keeps one open connection per server, on the
toolbox's private event loop (``mcp_client.Loop``), from discovery to the
end of the tool loop, when ``close`` ends them all.

A connection is held by a task of its own (``_Held``): the ``mcp`` client is
an async context manager whose cancel scopes must be entered and left by the
same task, while calls come from other tasks.

Reconnecting is bounded: a server gets ``reconnect_budget`` new connections
after its first, then its calls are refused without sending (``not_run``).
A call is sent on a new connection only when it provably did not run on the
old one:

- the old connection was already closed before the request left (its holder
  ended or its dispatcher says closed): the request was never sent;
- the server answered "session terminated": per the MCP transport it did not
  process the request. That one is sent once more, never twice.

A request that may have reached the server (a timeout, a connection that
closed while it waited) is never sent again: its outcome is ``unknown``
(``mcp_outcome``).

Every start (the first and each reconnect) is announced through ``on_start``
before it happens, so a stdio start stays audited; ``on_start`` raising
stops the start. Reconnection follows DeepSeek Harness's connection
generations and reconnect budget (MIT licence, Copyright (c) 2026 DeepSeek),
``packages/mcp/mcp-client/src/connection.ts``, without its timers: the
budget counts starts, and a run is short.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from mcp.shared.exceptions import MCPError

from services.tools import mcp_client, mcp_outcome

logger = logging.getLogger("fabrique-task-worker")

CLOSE_TIMEOUT_SECONDS = 5.0


class _Held:
    """One open connection, entered and left by its own task."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.client: Any = None
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    async def open(self, timeout: float) -> None:
        ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._hold(ready))
        try:
            await asyncio.wait_for(asyncio.shield(ready), timeout)
        except BaseException:
            await self.close()
            raise

    async def _hold(self, ready: asyncio.Future) -> None:
        try:
            async with mcp_client.connect(self.spec) as client:
                self.client = client
                if not ready.done():
                    ready.set_result(None)
                await self._stop.wait()
        except asyncio.CancelledError:
            if not ready.done():
                ready.cancel()
            raise
        except Exception as exc:  # Handed to the opener; else read by ``close``.
            if not ready.done():
                ready.set_exception(exc)
            raise
        finally:
            self.client = None

    @property
    def alive(self) -> bool:
        """False once the connection is known closed: its holder ended, or the
        client's dispatcher marked it closed (checked defensively, since that
        flag is the package's own). Unknown counts as alive."""
        if self.client is None or self._task is None or self._task.done():
            return False
        session = getattr(self.client, "session", None)
        dispatcher = getattr(session, "_dispatcher", None)
        return getattr(dispatcher, "_closed", False) is not True

    @property
    def instructions(self) -> str | None:
        text = getattr(self.client, "instructions", None)
        return text if isinstance(text, str) and text.strip() else None

    async def close(self) -> None:
        self._stop.set()
        task = self._task
        if task is None:
            return
        if not task.done():
            await asyncio.wait({task}, timeout=CLOSE_TIMEOUT_SECONDS)
        if not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=CLOSE_TIMEOUT_SECONDS)
        if task.done() and not task.cancelled() and task.exception() is not None:
            logger.info(
                "MCP connection to %s ended: %s",
                self.spec.get("name"),
                mcp_outcome.reason_of(task.exception()),
            )


class Connections:
    """The open connections of one toolbox, by server name. Every method runs
    on the toolbox's event loop."""

    def __init__(
        self,
        *,
        connect_timeout: float,
        reconnect_budget: int,
        on_start: Callable[[dict[str, Any], str], None] | None = None,
    ) -> None:
        self.connect_timeout = connect_timeout
        self.reconnect_budget = max(0, int(reconnect_budget))
        self._on_start = on_start
        self._held: dict[str, _Held] = {}
        self._starts: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Each server's instructions from its latest initialisation.
        self.instructions: dict[str, str] = {}

    def starts(self, name: str) -> int:
        """How many connections were opened to *name* (the backend's count)."""
        return self._starts.get(name, 0)

    async def _client(self, spec: dict[str, Any], purpose: str) -> Any:
        """The open connection's client for *spec*, opening one if none is
        alive. Raises ``mcp_outcome.NotRun`` when it cannot: nothing was sent."""
        name = spec["name"]
        lock = self._locks.setdefault(name, asyncio.Lock())
        async with lock:
            held = self._held.get(name)
            if held is not None and held.alive:
                return held.client
            if held is not None:
                await held.close()
                self._held.pop(name, None)
            starts = self._starts.get(name, 0)
            if starts > self.reconnect_budget:
                raise mcp_outcome.NotRun(
                    f"the server's reconnect budget ({self.reconnect_budget}) is spent"
                )
            self._starts[name] = starts + 1
            try:
                if self._on_start is not None:
                    await asyncio.to_thread(self._on_start, spec, purpose)
                held = _Held(spec)
                await held.open(self.connect_timeout)
            except Exception as exc:  # Nothing was sent: the call did not run.
                raise mcp_outcome.NotRun(mcp_outcome.reason_of(exc)) from exc
            self._held[name] = held
            if held.instructions:
                self.instructions[name] = held.instructions
            return held.client

    async def list_tools(self, spec: dict[str, Any]) -> list[dict[str, Any]]:
        """The tools *spec*'s server advertises, on the held connection."""
        client = await self._client(spec, "discovery")
        return await mcp_client.list_tools_on(client)

    async def call_tool(
        self,
        spec: dict[str, Any],
        name: str,
        arguments: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        """One call: ``{"text", "is_error", "outcome"}``. An error other than
        the server's (``MCPError``) or a refused start is raised, for the
        caller to classify (``mcp_outcome.failed``)."""
        resent = False
        while True:
            try:
                client = await self._client(spec, f"call {name}")
            except mcp_outcome.NotRun as exc:
                return mcp_outcome.failed(exc)
            try:
                result = await client.call_tool(
                    name, arguments, read_timeout_seconds=timeout
                )
            except MCPError as exc:  # Any other error: the caller classifies it.
                if mcp_outcome.session_terminated(exc) and not resent:
                    # Not processed by the server: sent once more on a new
                    # connection (``_client`` sees the old one is ended).
                    resent = True
                    await self._drop(spec["name"])
                    continue
                return mcp_outcome.failed(exc)
            return {
                "text": mcp_client.result_text(result),
                "is_error": bool(result.is_error),
                "outcome": mcp_outcome.COMPLETED,
            }

    async def _drop(self, name: str) -> None:
        held = self._held.pop(name, None)
        if held is not None:
            await held.close()

    async def close(self) -> None:
        """Close every connection (stdio servers end)."""
        held, self._held = list(self._held.values()), {}
        for connection in held:
            await connection.close()
