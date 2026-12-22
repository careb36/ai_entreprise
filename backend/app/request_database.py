"""What one request may take of the database, and for how long (issue #1001).

A request's queries run on a thread (``off_loop``). Two pools could then run
out: AnyIO's threads and SQLAlchemy's connections. They fit like this:

- **Slots.** At most ``SLOTS`` requests hold a session at once in a process.
  The next one waits for a slot on the event loop, with no thread and no
  connection, for ``SLOT_WAIT_SECONDS``, then answers 503 ``database_busy``.
  A request with a slot uses one thread at a time, or two when an await of its
  own needs one, and ``2 * SLOTS`` is under AnyIO's 40: it never waits for a
  thread held by a request that waits for its connection.
- **Connections.** ``database.engine`` may open ``SLOTS`` and ten more, for the
  second connection some requests take (an advisory lock, a reader with its own
  session) and for the workers in the same process.
- **``/health``, ``/health/live`` and ``/health/ready``** take no slot, no
  thread of the pool and no connection of the engine.

No wait for the database is without end. In a request, on Postgres:

- a statement, with the locks it waits for, ends after
  ``STATEMENT_TIMEOUT_SECONDS`` (Postgres cancels it);
- a server that says nothing at all (stopped, or a network that swallows
  packets) cannot cancel: after ``SILENCE_SECONDS`` the connection is cut from
  this side, which ends the call with an error and frees its thread.

Both bound one call, not the request: a request that waits minutes for a model
or the daemon is not cut. The workers' own queries are not bounded here.
"""

import asyncio
import os
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import Any, ParamSpec, TypeVar
from weakref import WeakKeyDictionary

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from logging_config import logger
from psycopg2.extensions import connection as PgConnection
from psycopg2.extensions import cursor as PgCursor
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

P = ParamSpec("P")
T = TypeVar("T")

SLOTS = 15
SLOT_WAIT_SECONDS = 10.0
STATEMENT_TIMEOUT_SECONDS = 30
# More than the statement's: Postgres, when it can, says why itself.
SILENCE_SECONDS = 35.0
RETRY_AFTER_SECONDS = 5

BUSY = "database_busy"
UNAVAILABLE = "database_unavailable"
MESSAGES = {
    BUSY: "Too many requests are using the database. Try again in a moment.",
    UNAVAILABLE: "The database did not answer. Try again in a moment.",
}

# Whether this code serves a request. Threads and tasks a request starts copy it.
_in_request: ContextVar[bool] = ContextVar("in_request", default=False)
_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)


def in_request() -> bool:
    """Whether this code runs for an HTTP request, on any thread or task of it."""
    return _in_request.get()


class InRequestMiddleware:
    """Marks what runs for an HTTP request, so its queries are bounded."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            _in_request.set(True)
        await self.app(scope, receive, send)


@asynccontextmanager
async def slot() -> AsyncIterator[None]:
    """One of the process's ``SLOTS``, or 503 when none frees up in time."""
    loop = asyncio.get_running_loop()
    slots = _slots.get(loop)
    if slots is None:
        slots = _slots[loop] = asyncio.Semaphore(SLOTS)
    try:
        async with asyncio.timeout(SLOT_WAIT_SECONDS):
            await slots.acquire()
    except TimeoutError:
        logger.warning("No database slot in %.0f s: 503", SLOT_WAIT_SECONDS)
        raise HTTPException(
            status_code=503,
            detail={"code": BUSY, "message": MESSAGES[BUSY]},
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from None
    try:
        yield
    finally:
        slots.release()


async def in_slot(call: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """*call*, which opens its own session, on a thread and in a slot: for a
    route that must stay on the loop (the live stream)."""
    async with slot():
        return await run_in_threadpool(call, *args, **kwargs)


# --- the server's bound ------------------------------------------------------


def bound_statements(engine: Engine) -> None:
    """Give every transaction a request opens on *engine*, a Postgres one, a
    statement timeout."""

    @event.listens_for(engine, "begin")
    def _begin(connection: Connection) -> None:
        if in_request():
            connection.exec_driver_sql(
                f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_SECONDS * 1000}"
            )


# --- this side's bound -------------------------------------------------------


class _Silence:
    """Cuts the connections whose call has waited ``SILENCE_SECONDS``.

    libpq waits in ``poll`` with no limit, and a stopped server's kernel still
    acknowledges what is sent, so neither TCP nor Postgres ends the call.
    Shutting the socket down does: libpq reads the end of the stream and
    raises, and SQLAlchemy discards the connection.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: dict[int, tuple[float, int]] = {}  # socket by thread
        self._thread: threading.Thread | None = None

    @contextmanager
    def watched(self, connection: PgConnection) -> Iterator[None]:
        if not in_request() or connection.closed:
            yield
            return
        me = threading.get_ident()
        with self._lock:
            self._calls[me] = (time.monotonic() + SILENCE_SECONDS, connection.fileno())
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._watch, name="database-silence", daemon=True
                )
                self._thread.start()
        try:
            yield
        finally:
            # Under the lock: the socket's number is never reused while it is cut.
            with self._lock:
                self._calls.pop(me, None)

    def _watch(self) -> None:
        while True:
            time.sleep(min(1.0, SILENCE_SECONDS / 5))
            self.cut_overdue()

    def cut_overdue(self) -> None:
        with self._lock:
            now = time.monotonic()
            for thread, (deadline, number) in list(self._calls.items()):
                if now < deadline:
                    continue
                del self._calls[thread]
                logger.error(
                    "Postgres said nothing for %.0f s: connection cut", SILENCE_SECONDS
                )
                try:
                    with socket.socket(fileno=os.dup(number)) as wire:
                        wire.shutdown(socket.SHUT_RDWR)
                except OSError as exc:  # it ended by itself
                    logger.debug("The connection had already ended: %s", exc)


_silence = _Silence()


class BoundedCursor(PgCursor):
    def execute(self, query: Any, vars: Any = None) -> None:
        with _silence.watched(self.connection):
            super().execute(query, vars)

    def executemany(self, query: Any, vars_list: Any) -> None:
        with _silence.watched(self.connection):
            super().executemany(query, vars_list)


class BoundedConnection(PgConnection):
    """psycopg2's connection, whose calls in a request do not wait for ever."""

    def commit(self) -> None:
        with _silence.watched(self):
            super().commit()

    def rollback(self) -> None:
        with _silence.watched(self):
            super().rollback()


# --- the answer --------------------------------------------------------------


async def _unavailable(request: Request, exc: Exception) -> JSONResponse:
    # The driver's own words only: SQLAlchemy's text repeats the parameters.
    logger.error(
        "Database unavailable on %s: %s: %s",
        request.method,
        type(exc).__name__,
        str(getattr(exc, "orig", None) or "no free connection").strip()[:300],
    )
    return JSONResponse(
        status_code=503,
        content={"detail": {"code": UNAVAILABLE, "message": MESSAGES[UNAVAILABLE]}},
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


def setup_request_database(app: FastAPI) -> None:
    """Bound the requests' database work and answer 503 when it is given up."""
    app.add_middleware(InRequestMiddleware)
    app.add_exception_handler(OperationalError, _unavailable)
    app.add_exception_handler(PoolTimeout, _unavailable)
