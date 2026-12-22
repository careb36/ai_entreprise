"""One migration at a time across replicas (issue #962).

Every backend container runs ``alembic upgrade head`` on start, so several
replicas may start it together. ``alembic/env.py`` runs its migrations inside
:func:`held`: on Postgres an advisory lock, taken before Alembic reads the
database's version, so the replica that waited finds the schema at head and
has nothing to do. Any other database (SQLite) takes no lock.

The wait is bounded (``WAIT_SECONDS``): past it the migration stops with
:class:`MigrationLockTimeout`, nothing changed, and the container's restart
tries again. The lock belongs to the connection, so a replica that dies
mid-migration releases it, and Postgres rolls its transaction back.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from logging_config import setup_logger
from services.platform.locks import lock_key
from sqlalchemy import text
from sqlalchemy.engine import Connection

logger = setup_logger("fabrique-migrations")

SCHEMA_MIGRATION = "schema-migration"
# Below the time the Kubernetes startup probe allows (deployment/k8s/backend.yaml).
WAIT_SECONDS = 600.0
POLL_SECONDS = 1.0
LOG_EVERY_SECONDS = 30.0


class MigrationLockTimeout(RuntimeError):
    """Another process held the migration lock for the whole wait."""


@contextmanager
def held(connection: Connection, wait_seconds: float = WAIT_SECONDS) -> Iterator[None]:
    """Run the body as the only migration of this database (Postgres only).

    A *connection* already in a transaction (``migrations.upgrade_to_head``)
    takes the lock for that transaction: released any earlier, another
    replica would read the version before the commit. Otherwise it is a
    session lock, and the connection is handed over outside a transaction, so
    Alembic opens and commits its own.
    """
    if connection.dialect.name != "postgresql":
        yield
        return
    in_transaction = connection.in_transaction()
    key = lock_key(SCHEMA_MIGRATION)
    _acquire(connection, key, in_transaction, wait_seconds)
    if in_transaction:
        yield
        return
    try:
        yield
    except BaseException:
        # The connection may be unusable; closing it releases the lock.
        connection.invalidate()
        raise
    connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
    connection.commit()


def _acquire(
    connection: Connection, key: int, in_transaction: bool, wait_seconds: float
) -> None:
    function = "pg_try_advisory_xact_lock" if in_transaction else "pg_try_advisory_lock"
    started = time.monotonic()
    next_log = started
    while True:
        acquired = connection.execute(
            text(f"SELECT {function}(:k)"),
            {"k": key},
        ).scalar()
        if not in_transaction:
            connection.commit()
        now = time.monotonic()
        if acquired:
            if next_log > started:
                logger.info("Migration lock taken after %.0fs", now - started)
            return
        if now - started >= wait_seconds:
            raise MigrationLockTimeout(
                f"another process has been migrating this database for more than "
                f"{wait_seconds:.0f}s; nothing was changed here. Check that "
                "replica's log, then start this one again"
            )
        if now >= next_log:
            logger.info(
                "Waiting for another process to finish migrating this database "
                "(%.0fs of at most %.0fs)",
                now - started,
                wait_seconds,
            )
            next_log = now + LOG_EVERY_SECONDS
        time.sleep(POLL_SECONDS)
