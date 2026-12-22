"""database.py: the Postgres session is pinned to UTC.

The models write aware datetimes into ``timestamp`` columns and board
comments carry naive UTC text; only a UTC session keeps the two comparable.

And what a request may take of it (``app/request_database.py``, issue #1001):
one that waits for the database stops neither ``/health`` nor the next request
for ever.
"""

import asyncio
import contextvars
import socket
import threading
from types import SimpleNamespace

import anyio.to_thread
import database
import httpx
import pytest
import request_database
from sqlalchemy import event
from sqlmodel import create_engine


def test_postgres_connections_ask_for_a_utc_session():
    args = database.connect_args("postgresql+psycopg2://u:p@h:5432/db")
    assert args["options"] == "-c timezone=utc"


def test_a_postgres_whose_host_vanished_is_not_waited_for_for_ever():
    args = database.connect_args("postgresql+psycopg2://u:p@h:5432/db")
    assert args["connect_timeout"] == 10  # seconds
    assert args["tcp_user_timeout"] == 60_000  # milliseconds
    probes = args["keepalives_interval"] * args["keepalives_count"]
    assert args["keepalives_idle"] + probes == 60


def test_other_engines_get_no_options():
    assert database.connect_args("sqlite://") == {}


def test_the_backend_engine_is_postgres_so_the_pin_applies():
    assert database.engine.url.drivername == "postgresql+psycopg2"


# --- a request that waits for the database -----------------------------------


@pytest.fixture()
def hung(monkeypatch, tmp_path):
    """The app on a database whose first statement waits until ``answer`` is set."""
    engine = create_engine(f"sqlite:///{tmp_path / 'hung.db'}")
    state = SimpleNamespace(asked=threading.Event(), answer=threading.Event())

    @event.listens_for(engine, "before_cursor_execute")
    def _wait(*_args):
        state.asked.set()
        state.answer.wait(5)

    monkeypatch.setattr(database, "engine", engine)
    yield state
    state.answer.set()


def _client():
    from app.main import app

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


QUERY = "/v1/inbox?company_id=1"


async def _in_flight(client, hung):
    request = asyncio.create_task(client.get(QUERY))
    assert await asyncio.to_thread(hung.asked.wait, 4)
    return request


def test_health_answers_while_a_request_waits_for_the_database(hung):
    async def run():
        async with _client() as client:
            request = await _in_flight(client, hung)
            for path in ("/health/live", "/health"):
                answer = await asyncio.wait_for(client.get(path), 2)
                assert answer.status_code == 200
            assert not request.done()
            hung.answer.set()
            await request

    asyncio.run(run())


def test_with_every_slot_taken_the_next_request_is_told_and_health_answers(
    hung, monkeypatch
):
    monkeypatch.setattr(request_database, "SLOTS", 1)
    monkeypatch.setattr(request_database, "SLOT_WAIT_SECONDS", 0.1)

    async def run():
        async with _client() as client:
            first = await _in_flight(client, hung)
            refused = await client.get(QUERY)
            assert refused.status_code == 503
            assert refused.json()["detail"]["code"] == request_database.BUSY
            assert int(refused.headers["Retry-After"]) > 0
            assert (await client.get("/health")).status_code == 200
            hung.answer.set()
            await first
            # The slot came back with the end of the request.
            assert request_database.BUSY not in (await client.get(QUERY)).text

    asyncio.run(run())


def test_a_database_that_is_given_up_is_a_503_without_the_driver_s_words(monkeypatch):
    # Nothing listens there.
    gone = create_engine("postgresql+psycopg2://u@127.0.0.1:1/none")
    monkeypatch.setattr(database, "engine", gone)

    async def run():
        async with _client() as client:
            return await client.get(QUERY)

    answer = asyncio.run(run())
    assert answer.status_code == 503
    assert answer.json()["detail"] == {
        "code": request_database.UNAVAILABLE,
        "message": request_database.MESSAGES[request_database.UNAVAILABLE],
    }


def test_the_thread_pool_and_the_connection_pool_fit_the_slots():
    async def threads():
        return anyio.to_thread.current_default_thread_limiter().total_tokens

    # A request with a slot uses two threads at most, so it always finds one.
    assert 2 * request_database.SLOTS <= asyncio.run(threads())
    connections = database.POOL_SIZE + database.POOL_OVERFLOW
    assert connections >= request_database.SLOTS + 10
    # Postgres, when it can answer, gives the reason before the cut.
    assert request_database.SILENCE_SECONDS > request_database.STATEMENT_TIMEOUT_SECONDS


def _silent_call(silence):
    """A call on a connection whose server never answers, in a thread."""
    ours, theirs = socket.socketpair()
    connection = SimpleNamespace(closed=0, fileno=ours.fileno)
    ended = threading.Event()

    def call():
        with silence.watched(connection):
            ours.recv(1)  # returns only when the stream ends
        ended.set()

    context = contextvars.copy_context()
    threading.Thread(target=context.run, args=(call,), daemon=True).start()
    return ended, theirs


def test_a_silent_server_is_cut_in_a_request_and_left_alone_elsewhere(monkeypatch):
    monkeypatch.setattr(request_database, "SILENCE_SECONDS", 0.2)
    worker, peer = _silent_call(request_database._Silence())
    token = request_database._in_request.set(True)
    try:
        request, _peer = _silent_call(request_database._Silence())
    finally:
        request_database._in_request.reset(token)
    assert request.wait(5)
    assert not worker.is_set()
    peer.close()
    assert worker.wait(5)
