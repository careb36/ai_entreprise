"""A request's wait for a real Postgres ends (``app/request_database.py``).

Called by ``test_replicas.py`` when ``REPLICAS_POSTGRES_URL`` is set.
"""

import time

import database
import pytest
import request_database
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import create_engine


def _ends(engine, statement) -> float:
    began = time.monotonic()
    with pytest.raises(OperationalError), engine.connect() as connection:
        connection.execute(text(statement))
    return time.monotonic() - began


def check(url: str, monkeypatch) -> None:
    engine = create_engine(
        url, pool_pre_ping=True, connect_args=database.connect_args(url)
    )
    request_database.bound_statements(engine)
    monkeypatch.setattr(request_database, "STATEMENT_TIMEOUT_SECONDS", 1)
    # Outside a request, as in a worker, nothing is cut.
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_sleep(1.5)"))
    token = request_database._in_request.set(True)
    try:
        # Another connection holds the table: Postgres cancels the wait.
        with engine.connect() as holder:
            holder.execute(text("LOCK TABLE users IN ACCESS EXCLUSIVE MODE"))
            assert _ends(engine, "SELECT count(*) FROM users") < 4
        # Postgres does not answer at all: the connection is cut from here.
        monkeypatch.setattr(request_database, "STATEMENT_TIMEOUT_SECONDS", 60)
        monkeypatch.setattr(request_database, "SILENCE_SECONDS", 1.0)
        assert _ends(engine, "SELECT pg_sleep(20)") < 5
        # The pool gives a new connection to the next request.
        with engine.connect() as connection:
            assert connection.execute(text("SELECT 1")).scalar() == 1
    finally:
        request_database._in_request.reset(token)
        engine.dispose()
