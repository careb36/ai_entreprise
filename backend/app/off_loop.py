"""Where a request's code runs: its database work on a thread, its awaits on the loop.

SQLAlchemy's sessions here are synchronous, so a query blocks the thread it
runs on. FastAPI runs a plain ``def`` route or dependency on a thread of
AnyIO's pool and an ``async def`` one on the event loop, where a query that
waits stops every other request, ``/health/live`` included (issue #1001). So a
handler that uses the database is a ``def``, and what it must await (NATS, the
daemon) goes back to the loop with ``on_loop``: the handler keeps its thread and
its session, and only one of the two runs at a time.

``backend/tests/test_process_state.py`` (the code) and ``backend/tests/
_preconditions.py`` (every request the suite makes) hold the rule.
"""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from functools import partial
from typing import Any, ParamSpec, TypeVar

from anyio import from_thread

P = ParamSpec("P")
T = TypeVar("T")


def on_loop(call: Callable[P, Awaitable[T]], *args: P.args, **kwargs: P.kwargs) -> T:
    """``await call(*args, **kwargs)`` on the event loop, from a handler's thread.

    *call* must not query the database: it runs on the loop. Only a thread of
    AnyIO's pool can call this (a ``def`` handler, ``run_in_threadpool``).
    """
    return from_thread.run(partial(call, *args, **kwargs))


def start_task(
    call: Callable[..., Coroutine[Any, Any, Any]], *args: Any
) -> asyncio.Task[Any]:
    """``asyncio.create_task(call(*args))``, from the loop or from a handler's thread."""

    def start() -> asyncio.Task[Any]:
        return asyncio.get_running_loop().create_task(call(*args))

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return from_thread.run_sync(start)
    return start()
