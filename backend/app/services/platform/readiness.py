"""Whether this backend can serve now: ``GET /health/ready`` (issue #962).

Kubernetes and compose act on the status code, so it says one thing: 200 when
Postgres answers and the schema is not behind the code, 503 with the reason
otherwise. ``GET /health/live`` asks nothing of anyone: restarting a backend
does not repair its database.

- **NATS and the LLM proxy never make it unready.** Without them agents
  pause, but the board, the evidence and the sign-in keep working; every
  replica would leave the load balancer at once and take the UI with it.
  ``/health`` and ``/health/deep`` report them.
- **A schema ahead of the code stays ready** (``schema: ahead``). During a
  rolling upgrade the first new replica migrates while the old ones still
  serve; refusing there would take every old replica out before a new one is
  ready.

The check is bounded: one probe at a time on a thread of its own (the default
executor may be full of model calls) and a connection of its own (the pool may
be full of requests), with timeouts on connecting, on the statement and on the
wait. Its answer is reused for ``REUSE_SECONDS``, so a caller of this public
route cannot open connections at will. The body names no version, host or
driver error; those go to the log.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache
from typing import Any

import database
import migrations
from logging_config import logger
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.pool import NullPool

CONNECT_TIMEOUT_SECONDS = 2
STATEMENT_TIMEOUT_MS = 2000
WAIT_SECONDS = 3.0
REUSE_SECONDS = 1.0

READY = "ready"
NOT_READY = "not_ready"


@lru_cache(maxsize=1)
def _revisions() -> tuple[str, frozenset[str]]:
    """The migrations' head and every known revision; the scripts do not
    change while the process runs."""
    return migrations.head_revision(), migrations.known_revisions()


@lru_cache(maxsize=1)
def _bounded(engine: Engine) -> Engine:
    """*engine*'s database for the probe alone: no pool, a bound on every wait."""
    if engine.dialect.name != "postgresql":
        return engine
    return create_engine(
        engine.url,
        poolclass=NullPool,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
            # A server that vanished mid-statement: give up on its silence too.
            "tcp_user_timeout": STATEMENT_TIMEOUT_MS,
            "keepalives_idle": 5,
            "keepalives_interval": 2,
            "keepalives_count": 2,
        },
    )


def _result(postgres: str, schema: str, reason: str | None = None) -> dict[str, Any]:
    result = {
        "status": NOT_READY if reason else READY,
        "postgres": postgres,
        "schema": schema,
    }
    if reason:
        result["reason"] = reason
    return result


def probe(engine: Engine) -> dict[str, Any]:
    """Read the schema's version from *engine*'s database and judge it."""
    head, known = _revisions()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).first()
    except (OperationalError, ProgrammingError) as exc:
        if "alembic_version" in str(exc.orig):  # it answered: no such table
            return _result("up", "behind", "schema_behind")
        logger.warning("Readiness: Postgres did not answer: %s", exc.orig)
        return _result("down", "unknown", "postgres_unreachable")
    current = row[0] if row else None
    if current == head:
        return _result("up", "at_head")
    if current is not None and current not in known:
        return _result("up", "ahead")
    logger.warning("Readiness: the schema is at %s, the code needs %s", current, head)
    return _result("up", "behind", "schema_behind")


class Readiness:
    """One probe at a time, its answer shared by the callers that overlap it."""

    def __init__(
        self,
        run: Callable[[], dict[str, Any]],
        wait_seconds: float = WAIT_SECONDS,
        reuse_seconds: float = REUSE_SECONDS,
    ) -> None:
        self._run = run
        self._wait = wait_seconds
        self._reuse = reuse_seconds
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(1, thread_name_prefix="readiness")
        self._current: Future[tuple[float, dict[str, Any]]] | None = None

    def _timed(self) -> tuple[float, dict[str, Any]]:
        result = self._run()
        return time.monotonic(), result

    def _future(self) -> Future[tuple[float, dict[str, Any]]]:
        with self._lock:
            current = self._current
            if current is not None:
                if not current.done():
                    return current
                if (
                    current.exception() is None
                    and time.monotonic() - current.result()[0] < self._reuse
                ):
                    return current
            self._current = self._executor.submit(self._timed)
            return self._current

    async def check(self) -> dict[str, Any]:
        """The answer within ``wait_seconds``, whatever Postgres does."""
        waiting = asyncio.wrap_future(self._future())
        # ``wait`` leaves it running: a caller that gives up must not cancel
        # the probe the others wait for.
        done, _ = await asyncio.wait({waiting}, timeout=self._wait)
        if not done:
            return _result("down", "unknown", "postgres_timeout")
        if error := waiting.exception():
            logger.error("Readiness check failed", exc_info=error)
            return _result("unknown", "unknown", "check_failed")
        return waiting.result()[1]


_readiness = Readiness(lambda: probe(_bounded(database.engine)))


async def check() -> dict[str, Any]:
    return await _readiness.check()
