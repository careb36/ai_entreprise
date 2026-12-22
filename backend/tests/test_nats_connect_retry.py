"""
The backend keeps retrying NATS and starts its workers once connected (issue #103).

It also reconnects for as long as it lives, says so in ``/health``, and starts
a worker that ended again.

No broker is needed: ``NATSClient`` and the four workers are replaced with
fakes, and the backoff base is shrunk so the retries take milliseconds; the
reconnection tests run the real client against ``_Broker``.

Run with:
    cd backend && PYTHONPATH=.:app python3 -m pytest tests/test_nats_connect_retry.py -q
"""

import asyncio
import time
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import lifecycle
import nats
import nats_connection
import pytest
from nats_client import NATSClient
from services.platform import healthcheck


class _FlakyNATSClient:
    """Fails ``connect`` a set number of times, then succeeds."""

    def __init__(self, failures: int):
        self.failures = failures
        self.connect_calls = 0
        self.nc = None
        self.subscriptions = {}
        self.closed = False

    async def connect(self):
        self.connect_calls += 1
        if self.connect_calls <= self.failures:
            raise ConnectionRefusedError("nats not up yet")
        self.nc = object()

    async def enable_jetstream(self):
        return False

    async def request(self, subject, payload, timeout=5.0):
        return {"assistants": []}

    async def close(self):
        self.closed = True


async def _wait_until(predicate, timeout: float = 1.0) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.005)
    return predicate()


def _patch_startup(stack: ExitStack, client, base_delay: float) -> dict:
    workers = {
        name: stack.enter_context(patch(f"lifecycle.{name}", new=AsyncMock()))
        for name in (
            "_listen_to_nats",
            "process_outbox",
            "process_agent_tasks",
            "process_backlog_tasks",
        )
    }
    stack.enter_context(patch("lifecycle.prepare_database", return_value=None))
    stack.enter_context(
        patch("lifecycle.get_neo4j_driver", side_effect=Exception("neo4j stubbed"))
    )
    stack.enter_context(patch("lifecycle.NATSClient", return_value=client))
    stack.enter_context(
        patch.object(
            lifecycle, "NATS_CONNECT_BACKOFF_BASE_SECONDS", base_delay, create=True
        )
    )
    return workers


@pytest.mark.asyncio
async def test_workers_start_once_after_connect_retries():
    client = _FlakyNATSClient(failures=2)
    app = SimpleNamespace(state=SimpleNamespace())

    with ExitStack() as stack:
        workers = _patch_startup(stack, client, base_delay=0.001)
        await lifecycle.startup(app)

        started = await _wait_until(
            lambda: all(worker.await_count for worker in workers.values())
        )
        # Give a duplicate start, if any, the chance to happen.
        await asyncio.sleep(0.05)

        assert started, "workers never started after NATS became reachable"
        assert client.connect_calls == 3
        for name, worker in workers.items():
            assert worker.await_count == 1, f"{name} started {worker.await_count}x"
        assert app.state.nats_client is client
        assert app.state.nats_state == "connected"

        await lifecycle.shutdown(app)

    assert client.closed


@pytest.mark.asyncio
async def test_shutdown_during_backoff_cancels_cleanly():
    client = _FlakyNATSClient(failures=10**6)
    app = SimpleNamespace(state=SimpleNamespace())

    with ExitStack() as stack:
        workers = _patch_startup(stack, client, base_delay=30.0)
        await lifecycle.startup(app)

        assert await _wait_until(lambda: client.connect_calls >= 1)
        assert getattr(app.state, "nats_state", None) == "connecting"
        assert app.state.nats_client is None

        # The connector is asleep in a 30 s backoff; shutdown must not wait it out.
        await asyncio.wait_for(lifecycle.shutdown(app), timeout=1.0)

        assert app.state.nats_connect_task.cancelled()
        assert client.connect_calls == 1
        for worker in workers.values():
            worker.assert_not_awaited()
    assert not lifecycle._background_tasks


@pytest.mark.asyncio
async def test_backoff_doubles_and_caps(monkeypatch):
    client = _FlakyNATSClient(failures=7)
    app = SimpleNamespace(state=SimpleNamespace(nats_workers_started=True))
    delays: list[float] = []

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(lifecycle.asyncio, "sleep", fake_sleep)
    await lifecycle._connect_nats_and_start_workers(app, client)

    assert delays == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert app.state.nats_state == "connected"


def test_health_reports_nats_state(test_client):
    from app.main import app

    # The conftest fake NATS client connects at once; wait for the connector.
    deadline = time.monotonic() + 2.0
    while getattr(app.state, "nats_state", None) != "connected":
        assert time.monotonic() < deadline, "connector never reported connected"
        time.sleep(0.01)

    body = test_client.get("/health").json()
    # Tests off makes it degraded (issue #766); NATS has no say in that.
    assert body["status"] == body["verification"]["status"]
    assert "timestamp" in body
    assert body["nats"]["state"] == "connected"
    assert set(body["nats"]) == {
        "state",
        "connected",
        "jetstream",
        "authenticated",
        "tls",
    }


# --- the connection after it is made ------------------------------------------


class _Broker:
    """The few words of the NATS protocol a client needs to connect."""

    def __init__(self):
        self.port = 0
        self.server = None
        self.writers = []
        self.lines = []

    async def start(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", self.port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def _serve(self, reader, writer):
        self.writers.append(writer)
        writer.write(
            b'INFO {"server_id":"T","version":"2.10.0","max_payload":1048576,'
            b'"headers":true,"proto":1}\r\n'
        )
        while line := await reader.readline():
            self.lines.append(line.strip())
            if line.startswith(b"PING"):
                writer.write(b"PONG\r\n")
        writer.close()

    async def stop(self):
        self.server.close()
        for writer in self.writers:
            writer.close()
        self.writers.clear()
        await self.server.wait_closed()


@pytest.mark.asyncio
async def test_a_broker_away_for_longer_than_the_library_waits_is_reconnected(
    monkeypatch, caplog
):
    monkeypatch.setattr(nats_connection, "RECONNECT_WAIT_SECONDS", 0.002)
    broker = _Broker()
    await broker.start()
    client = NATSClient(f"nats://127.0.0.1:{broker.port}")
    failures = []
    log_error = client.watch.on_error

    async def on_error(error):
        failures.append(error)
        await log_error(error)

    client.watch.on_error = on_error
    assert client.state == "connecting"
    await client.connect()
    assert client.connected
    await client.subscribe("glassroom.>", AsyncMock())
    await client.nc.flush()

    await broker.stop()
    # Past the library's own limit, after which it closes the connection.
    limit = nats.aio.client.DEFAULT_MAX_RECONNECT_ATTEMPTS
    assert await _wait_until(lambda: len(failures) > limit + 5, timeout=10)
    assert client.state == "disconnected"
    assert not client.connected

    broker.lines.clear()
    await broker.start()
    assert await _wait_until(lambda: client.connected, timeout=5)
    assert [line for line in broker.lines if line.startswith(b"SUB glassroom.>")]
    # One line for the loss, one per kind of error: not one per attempt.
    logged = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(logged) < 6

    await client.close()
    assert client.state == "closed"
    # The end the backend asked for is no error.
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    await broker.stop()


@pytest.mark.asyncio
async def test_the_first_connection_waits_for_the_broker(monkeypatch):
    monkeypatch.setattr(nats_connection, "RECONNECT_WAIT_SECONDS", 0.002)
    broker = _Broker()
    await broker.start()
    await broker.stop()  # its port, with nobody on it
    client = NATSClient(f"nats://127.0.0.1:{broker.port}")
    connecting = asyncio.create_task(client.connect())
    await asyncio.sleep(0.05)
    assert not connecting.done()
    assert client.state == "connecting"

    await broker.start()
    await asyncio.wait_for(connecting, timeout=5)
    assert client.connected
    await client.close()
    await broker.stop()


@pytest.mark.asyncio
async def test_a_connection_the_server_ends_for_good_is_an_error(caplog):
    client = NATSClient("nats://test")
    client.watch.connected()
    await client.watch.on_disconnected()
    await client.watch.on_closed()
    assert client.state == "closed"
    assert "until the backend restarts" in caplog.text
    client.nc = SimpleNamespace(is_connected=False)
    assert "restart the backend" in (await healthcheck.probe_nats(client))["reason"]


def test_health_says_nats_is_disconnected(test_client):
    from app.main import app

    client = NATSClient("nats://test")
    client.nc = SimpleNamespace(is_connected=False)
    client.watch.connected()
    asyncio.run(client.watch.on_disconnected())
    previous = app.state.nats_client
    app.state.nats_client = client
    try:
        shallow = test_client.get("/health")
        deep = test_client.get("/health/deep").json()
    finally:
        app.state.nats_client = previous

    # Liveness: the process is well, and says its bus is not.
    assert shallow.status_code == 200
    assert shallow.json()["nats"]["state"] == "disconnected"
    assert shallow.json()["nats"]["connected"] is False
    assert deep["nats"] == "disconnected"
    assert deep["components"]["nats"] == {"status": "down", "reason": "disconnected"}
    assert deep["status"] in ("degraded", "down")


# --- the workers after they start ---------------------------------------------


@pytest.mark.asyncio
async def test_a_worker_that_ends_is_logged_and_started_again(monkeypatch, caplog):
    monkeypatch.setattr(lifecycle, "WORKER_RESTART_BASE_SECONDS", 0.001)
    starts = []

    async def worker():
        starts.append(len(starts))
        if len(starts) == 1:
            raise RuntimeError("boom")
        if len(starts) == 2:
            return
        if len(starts) == 3:
            raise asyncio.CancelledError  # a future it awaited was cancelled
        await asyncio.Event().wait()

    lifecycle._supervise("some_worker", worker)
    assert await _wait_until(lambda: len(starts) == 4)
    ended = [r.getMessage() for r in caplog.records if "some_worker" in r.getMessage()]
    assert len(ended) == 3
    assert "boom" in ended[0]
    assert "it returned" in ended[1]

    app = SimpleNamespace(state=SimpleNamespace(nats_client=None))
    await asyncio.wait_for(lifecycle.shutdown(app), timeout=1.0)
    await asyncio.sleep(0.01)
    assert len(starts) == 4
    assert not lifecycle._background_tasks


@pytest.mark.asyncio
async def test_a_worker_that_keeps_ending_waits_longer_each_time(monkeypatch):
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)
        if len(delays) == 8:
            raise KeyboardInterrupt

    async def worker():
        raise RuntimeError("boom")

    monkeypatch.setattr(lifecycle.asyncio, "sleep", fake_sleep)
    with pytest.raises(KeyboardInterrupt):
        await lifecycle._keep_running("some_worker", worker)
    assert delays == [5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 300.0, 300.0]


@pytest.mark.asyncio
async def test_a_worker_that_only_subscribes_ends_once_it_did(monkeypatch):
    monkeypatch.setattr(lifecycle, "WORKER_RESTART_BASE_SECONDS", 0.001)
    subscribe = AsyncMock(side_effect=[RuntimeError("not yet"), None])
    await asyncio.wait_for(
        lifecycle._keep_running("listener", subscribe, registers=True), timeout=1.0
    )
    assert subscribe.await_count == 2


@pytest.mark.asyncio
async def test_a_restarted_worker_keeps_the_consumer_it_already_has():
    client = NATSClient("nats://test")
    subscribed = AsyncMock(return_value=SimpleNamespace(messages=_never()))
    client.nc = SimpleNamespace(subscribe=subscribed, close=AsyncMock())

    for _ in range(2):
        await client.consume("task.assign", "task-worker", AsyncMock())

    assert subscribed.await_count == 1
    await client.close()


async def _never():
    await asyncio.Event().wait()
    yield
