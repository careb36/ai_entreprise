"""MCP fakes for the tests (issue #934): a recorder of every server start,
and in-process servers that hang, keep state per session or send
instructions, reached through the same client code production uses."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace

from mcp.server.mcpserver import Context, MCPServer
from mcp_types import ToolAnnotations
from services.tools import mcp_client


def record_starts(monkeypatch) -> list[dict]:
    """Patch every way the backend starts a server (the API's one-off
    listing and a toolbox's held connection) with a fake that records the
    spec and lists one tool, ``search``. Returns the recorded specs."""
    calls: list[dict] = []
    tool = SimpleNamespace(
        name="search", description="", input_schema={}, annotations=None
    )
    page = SimpleNamespace(tools=[tool], next_cursor=None)

    async def fake_list(spec):
        calls.append(spec)
        return [mcp_client._tool_dict(tool)]

    @contextlib.asynccontextmanager
    async def fake_connect(spec):
        calls.append(spec)
        yield SimpleNamespace(list_tools=lambda cursor: asyncio.sleep(0, page))

    monkeypatch.setattr(mcp_client, "list_tools", fake_list)
    monkeypatch.setattr(mcp_client, "connect", fake_connect)
    return calls


def slow_server() -> tuple[MCPServer, list]:
    """``slow__write`` takes far longer than a test's timeout (it records
    that it ran: the server got the request); ``slow__peek`` answers at once.
    Returns the server and the list of writes that started."""
    srv = MCPServer("slow")
    writes: list[str] = []

    @srv.tool()
    async def write(value: str) -> str:
        """Write a value, slowly."""
        writes.append(value)
        await asyncio.sleep(30)
        return "written"

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    def peek() -> str:
        """Read what was written."""
        return ",".join(writes)

    return srv, writes


def stateful_server() -> tuple[MCPServer, list]:
    """A server that keeps a counter for as long as its connection lives, as
    a stdio process (a browser, a transaction) would: ``counter__bump``
    answers the count. Returns the server and the state of each connection
    it served, in order."""
    connections: list[dict] = []

    @contextlib.asynccontextmanager
    async def per_connection(server):
        state = {"count": 0}
        connections.append(state)
        yield state

    srv = MCPServer(
        "counter", instructions="Call bump once per step.", lifespan=per_connection
    )

    @srv.tool()
    def bump(ctx: Context) -> str:
        """Count one more on this connection."""
        state = ctx.request_context.lifespan_context
        state["count"] += 1
        return str(state["count"])

    return srv, connections


def concurrent_server() -> tuple[MCPServer, dict]:
    """``ro__look`` sleeps briefly and records the most calls running at
    once (``peak``) and the order they finished in."""
    srv = MCPServer("ro")
    state = {"running": 0, "peak": 0, "done": []}

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def look(key: str, wait: float = 0.2) -> str:
        """Look a key up."""
        state["running"] += 1
        state["peak"] = max(state["peak"], state["running"])
        await asyncio.sleep(wait)
        state["running"] -= 1
        state["done"].append(key)
        return f"value of {key}"

    return srv, state
