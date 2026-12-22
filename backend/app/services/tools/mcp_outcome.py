"""What the backend knows about an MCP call that did not answer normally.

A call has one of three outcomes, recorded on its observation as
``outcome`` (issue #934):

- ``completed``: the server answered, with a result or an error. Whether the
  tool changed anything is the server's word.
- ``not_run``: nothing was sent. The operator's policy refused the start, the
  start could not be audited, the server could not be reached, its reconnect
  budget was spent, or it answered "session terminated" (the MCP transport
  specification: a server answers 404 to a request whose session it ended,
  without processing it).
- ``unknown``: the request was sent and no answer came: the call timed out,
  or the connection closed while it was in flight. The tool may have run.
  The model is told so and that the call was not retried, so it checks the
  effect before calling again instead of repeating a write.

Ported from DeepSeek Harness (MIT licence, Copyright (c) 2026 DeepSeek),
``packages/mcp/mcp-client/src/diagnostic.ts``: ``MCP_TIMEOUT`` and
``MCP_CONNECTION_CLOSED`` (outcome unknown) against ``MCP_SERVER_UNAVAILABLE``
(the tool did not run).
"""

from __future__ import annotations

from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

COMPLETED = "completed"
NOT_RUN = "not_run"
UNKNOWN = "unknown"
OUTCOMES = (COMPLETED, NOT_RUN, UNKNOWN)

# JSON-RPC codes the ``mcp`` package raises (``mcp_types``): a request that
# timed out, a connection that closed, and the stand-in for HTTP 404 on a
# session the server ended.
REQUEST_TIMEOUT = -32001
CONNECTION_CLOSED = -32000
INVALID_REQUEST = -32600
SESSION_TERMINATED = "Session terminated"


class NotRun(RuntimeError):
    """Raised before anything was sent: the call did not run."""


def error_code(exc: BaseException) -> int | None:
    """The JSON-RPC code of an ``mcp`` error, or ``None``."""
    error = getattr(exc, "error", None)
    code = getattr(error, "code", None)
    return code if isinstance(code, int) else None


def session_terminated(exc: BaseException) -> bool:
    """The server answered that it no longer knows the session: per the MCP
    transport it did not process the request, so it may be sent again on a
    new connection."""
    error = getattr(exc, "error", None)
    return (
        error_code(exc) == INVALID_REQUEST
        and getattr(error, "message", None) == SESSION_TERMINATED
    )


def classify(exc: BaseException) -> str:
    """The outcome of a call that raised *exc* after it may have been sent."""
    if isinstance(exc, NotRun) or session_terminated(exc):
        return NOT_RUN
    code = error_code(exc)
    if code in (REQUEST_TIMEOUT, CONNECTION_CLOSED):
        return UNKNOWN
    if code is not None:  # The server answered with a protocol error.
        return COMPLETED
    if isinstance(exc, (TimeoutError, FutureTimeoutError)):
        return UNKNOWN
    # Anything else after the request may have left (a transport error, a
    # cancelled wait): the backend cannot say it did not run.
    return UNKNOWN


def reason_of(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def model_text(outcome: str, reason: str) -> str:
    """What the model is told about a call that did not complete."""
    reason = reason[:300]
    if outcome == NOT_RUN:
        return (
            f"Error: the tool was not run ({reason}). Nothing was sent to the server."
        )
    if outcome == UNKNOWN:
        return (
            f"Error: the outcome of this call is unknown ({reason}). The request "
            "reached the server and no answer came back, so the tool may or may "
            "not have taken effect. It was not retried. Before calling it again, "
            "check whether it took effect (with a read-only tool if there is one); "
            "do not repeat a change blindly."
        )
    return f"Error: the server answered with an error ({reason})."


def failed(exc: BaseException) -> dict[str, Any]:
    """The result of a call that raised *exc*: text, ``is_error`` and outcome."""
    outcome = classify(exc)
    return {
        "text": model_text(outcome, reason_of(exc)),
        "is_error": True,
        "outcome": outcome,
    }
