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
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import lifecycle
import nats
import nats_connection
import process_roles
import pytest
import worker_runtime
import yaml
from nats_client import NATSClient
from services.loop.worker import deliver, intake
from services.planning import planning_reads
from services.platform import healthcheck
from services.producers.agent_worker import process_agent_tasks
from services.tools import developer_tools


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
        # The API's connection and the workers' retry side by side on one fake:
        # two failures, then one success each.
        assert client.connect_calls == 4
        for name, worker in workers.items():
            assert worker.await_count == 1, f"{name} started {worker.await_count}x"
        assert app.state.nats_client is client
        assert app.state.nats_state == "connected"
        assert app.state.worker_runtime.state.nats_client is client

        await lifecycle.shutdown(app)

    assert client.closed


@pytest.mark.asyncio
async def test_shutdown_during_backoff_cancels_cleanly():
    client = _FlakyNATSClient(failures=10**6)
    app = SimpleNamespace(state=SimpleNamespace())

    with ExitStack() as stack:
        workers = _patch_startup(stack, client, base_delay=30.0)
        await lifecycle.startup(app)

        assert await _wait_until(lambda: client.connect_calls >= 2)
        assert getattr(app.state, "nats_state", None) == "connecting"
        assert app.state.nats_client is None

        # The connector is asleep in a 30 s backoff; shutdown must not wait it out.
        await asyncio.wait_for(lifecycle.shutdown(app), timeout=1.0)

        assert app.state.nats_connect_task.cancelled()
        assert client.connect_calls == 2  # the API's and the workers', once each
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


# --- the workers' own loop, and a process of their own (issue #1001) -----------


async def _nothing(_runtime):
    pass


@pytest.mark.asyncio
async def test_a_worker_that_blocks_its_loop_leaves_the_api_s_alone(monkeypatch):
    """A synchronous query that hangs in a worker: the API's loop turns, and
    the workers are reported as stalled until it answers."""
    monkeypatch.setattr(worker_runtime, "STALLED_SECONDS", 0.05)
    monkeypatch.setattr(worker_runtime, "BEAT_SECONDS", 0.01)
    blocked, answer = threading.Event(), threading.Event()

    async def begin(_runtime):
        await asyncio.sleep(0.02)
        blocked.set()
        answer.wait(10)

    runtime = worker_runtime.WorkerRuntime(begin, _nothing, with_api=True)
    runtime.start()
    try:
        assert await _wait_until(blocked.is_set)
        assert await _wait_until(lambda: runtime.health()["state"] == "stalled")
        assert runtime.alive()
        # Stopping gives up on it instead of waiting for the database.
        assert await runtime.stop(timeout=0.01) is False
    finally:
        answer.set()
    assert await runtime.stop(timeout=5) is True
    assert runtime.health()["state"] == "stopped"


@pytest.mark.asyncio
async def test_a_worker_loop_that_fails_to_start_is_stopped_and_logged(caplog):
    async def begin(_runtime):
        raise RuntimeError("boom")

    runtime = worker_runtime.WorkerRuntime(begin, _nothing, with_api=True)
    runtime.start()
    assert await runtime.stop(timeout=5)
    assert "boom" in caplog.text


@pytest.mark.parametrize(
    ("value", "roles"),
    [
        ("api,workers", {"api", "workers"}),
        ("", {"api", "workers"}),
        (" API ", {"api"}),
        ("workers", {"workers"}),
    ],
)
def test_the_roles_a_setting_names(value, roles):
    assert process_roles.parse(value) == roles


def test_an_entry_point_refuses_roles_it_does_not_serve():
    for refused in (
        lambda: process_roles.parse("api,worker"),
        lambda: process_roles.of_api_process("workers"),
        lambda: process_roles.of_worker_process("api"),
    ):
        with pytest.raises(process_roles.RolesError, match="BACKEND_ROLES"):
            refused()
    # The default names both: each entry point then does its own part.
    assert process_roles.of_api_process("api,workers") == process_roles.ALL
    assert process_roles.of_worker_process("api,workers") == {"workers"}


@pytest.mark.asyncio
async def test_an_api_process_starts_no_worker():
    client = _FlakyNATSClient(failures=0)
    app = SimpleNamespace(state=SimpleNamespace(roles=frozenset({"api"})))
    with ExitStack() as stack:
        workers = _patch_startup(stack, client, base_delay=0.001)
        await lifecycle.startup(app)
        listener = workers.pop("_listen_to_nats")
        assert await _wait_until(lambda: listener.await_count == 1)
        await lifecycle.shutdown(app)
    assert client.connect_calls == 1
    for worker in workers.values():
        worker.assert_not_awaited()
    assert worker_runtime.health_of(app.state) == {"state": "elsewhere"}


@pytest.mark.asyncio
@pytest.mark.parametrize("roles", [{"api"}, {"api", "workers"}])
async def test_the_authors_a_request_starts_read_the_project(monkeypatch, roles):
    """The PO's plan and the specification's and architecture's authors run in
    the API: they reach the daemon with no worker in the process too."""
    client = _FlakyNATSClient(failures=0)
    asked = []

    async def request(subject, payload, timeout=5.0):
        asked.append((subject, payload["workspace_root"]))
        return {"entries": [], "files": [], "truncated": False}

    client.request = request
    monkeypatch.setattr(deliver, "_resolve_workspace_root", lambda _company: "/project")
    app = SimpleNamespace(state=SimpleNamespace(roles=frozenset(roles)))

    def read():  # as the routes do, in a thread
        box = planning_reads.toolbox(4)
        if box is None:
            return None
        call = {"id": "1", "function": {"name": "workspace__list", "arguments": "{}"}}
        try:
            return box.call(call, 1)
        finally:
            box.close()

    with ExitStack() as stack:
        workers = _patch_startup(stack, client, base_delay=0.001)
        # The real worker binds its own connection, then loops for ever.
        workers["process_backlog_tasks"].side_effect = intake.bind_daemon_tools
        await lifecycle.startup(app)
        assert await _wait_until(lambda: "nats" in developer_tools._bridge)
        observed = await asyncio.wait_for(asyncio.to_thread(read), timeout=5)
        await lifecycle.shutdown(app)

    assert observed is not None, "the author was offered no read of the project"
    assert ("workspace.list", "/project") in asked
    # Nothing is left bound to a loop that ended.
    assert await asyncio.to_thread(read) is None


def test_the_worker_process_serves_its_health_and_metrics_and_no_api(monkeypatch):
    import worker
    from fastapi.testclient import TestClient

    ready = {"status": "ready", "postgres": "up", "schema": "at_head"}
    monkeypatch.setattr(worker.readiness, "check", AsyncMock(return_value=ready))
    client = _FlakyNATSClient(failures=0)
    with ExitStack() as stack:
        workers = _patch_startup(stack, client, base_delay=0.001)
        http = stack.enter_context(TestClient(worker.app))
        deadline = time.monotonic() + 5
        while not workers["process_outbox"].await_count:
            assert time.monotonic() < deadline, "the workers never started"
            time.sleep(0.005)
        workers["_listen_to_nats"].assert_not_awaited()

        health = http.get("/health").json()
        assert health["roles"] == ["workers"]
        assert health["workers"]["state"] == "running"
        assert health["nats"]["state"] == "connected"
        assert http.get("/health/live").status_code == 200
        assert http.get("/health/ready").status_code == 200
        assert "fabrique_worker_loop_lag_seconds" in http.get("/metrics").text
        assert http.get("/v1/enterprise/companies").status_code == 404

        runtime = worker.app.state.worker_runtime
        monkeypatch.setattr(runtime, "health", lambda: {"state": "stalled"})
        refused = http.get("/health/ready")
        assert (refused.status_code, refused.json()["reason"]) == (
            503,
            "workers_stalled",
        )
        monkeypatch.setattr(runtime, "alive", lambda: False)
        assert http.get("/health/live").status_code == 503
        monkeypatch.undo()


@pytest.mark.asyncio
async def test_a_kickoff_goes_to_one_of_the_processes_that_run_the_workers(monkeypatch):
    monkeypatch.delenv("NATS_NAMESPACE", raising=False)
    client = NATSClient("nats://test")
    subscribed = AsyncMock(return_value=SimpleNamespace(messages=_never()))
    client.nc = SimpleNamespace(subscribe=subscribed, close=AsyncMock())
    await process_agent_tasks(client)
    subscribed.assert_awaited_once_with("workspace.generate", queue="agent-graph")
    await client.close()


def test_compose_runs_the_workers_apart_only_when_asked():
    root = Path(__file__).resolve().parents[2]
    services = yaml.safe_load((root / "docker-compose.yml").read_text())["services"]
    backend, worker = services["backend"], services["backend-worker"]
    # As before for everyone: one container with both roles.
    assert backend["environment"]["BACKEND_ROLES"] == "${BACKEND_ROLES:-api,workers}"
    assert "profiles" not in backend
    assert worker["profiles"] == ["workers"]
    # The same image and settings, but its role; it never migrates or is published.
    assert worker["build"] == backend["build"]
    differs = {
        name
        for name, value in worker["environment"].items()
        if backend["environment"].get(name) != value
    }
    assert differs == {"BACKEND_ROLES", "DB_AUTO_UPGRADE"}
    assert set(worker["environment"]) == set(backend["environment"])
    assert "alembic" not in " ".join(worker["command"])
    assert "ports" not in worker
