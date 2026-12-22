"""
Application lifecycle handlers for startup and shutdown events.
"""

import asyncio
from collections.abc import Awaitable, Callable

import nats_connection
import process_roles
from audit_signing import is_signing_enabled
from auth_tokens import is_auth_configured
from config import settings
from crypto import is_encryption_enabled
from database import ensure_memory_graph_schema, get_neo4j_driver, prepare_database
from llm_proxy_client import LLMProxyClient
from logging_config import logger
from memory_client import MemoryClient
from nats_auth import exposed_bind_warning
from nats_client import NATSClient
from services.integrations.anchoring import cadence_loop as anchor_cadence_loop
from services.integrations.outbox_service import process_outbox
from services.loop import acknowledgement_expiry, routines, run_window_gate
from services.loop.task_worker import process_backlog_tasks
from services.loop.worker.intake import bind_daemon_tools
from services.producers.agent_worker import process_agent_tasks
from services.release import integration_jobs, workflow_runs
from services.tools import developer_tools
from services.workspace import daemon_liveness
from worker_runtime import WorkerRuntime

# Retained task references for graceful cancellation on shutdown: the API
# loop's and the workers' (``worker_runtime``), each cancelled on its own loop.
_background_tasks: set[asyncio.Task] = set()

# NATS connection state exposed by the health endpoints until the client is
# connected; from then on the client says it (``NATSClient.state``).
NATS_STATE_CONNECTING = nats_connection.CONNECTING
NATS_STATE_CONNECTED = nats_connection.CONNECTED

# Reconnect backoff for the initial NATS connection: 1s, 2s, 4s, ... capped.
NATS_CONNECT_BACKOFF_BASE_SECONDS = 1.0
NATS_CONNECT_BACKOFF_MAX_SECONDS = 30.0

# Restart backoff of a worker that ended: 5s, 10s, 20s, ... capped, and back to
# the start once it ran for WORKER_STABLE_SECONDS.
WORKER_RESTART_BASE_SECONDS = 5.0
WORKER_RESTART_MAX_SECONDS = 300.0
WORKER_STABLE_SECONDS = 300.0


def _on_task_done(task: asyncio.Task) -> None:
    """Log unexpected exits from background worker tasks."""
    _background_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error(
            "Background worker task '%s' exited with an exception: %s",
            task.get_name(),
            exc,
            exc_info=exc,
        )


async def _keep_running(
    name: str, start: Callable[[], Awaitable[None]], registers: bool = False
) -> None:
    """Run a worker for the life of the process: one that ends is logged and
    started again after a backoff (*registers*: it only subscribes, so
    returning is its normal end). Cancelling this task ends it."""
    clock = asyncio.get_running_loop().time
    delay = WORKER_RESTART_BASE_SECONDS
    while True:
        began = clock()
        ended: BaseException | None = None
        try:
            await start()
            if registers:
                return
        except asyncio.CancelledError as exc:
            task = asyncio.current_task()
            if task is None or task.cancelling():
                raise  # shutdown
            ended = exc  # cancelled from inside: a future it awaited was dropped
        except Exception as exc:  # noqa: BLE001 - Logged below with its traceback.
            ended = exc
        if clock() - began >= WORKER_STABLE_SECONDS:
            delay = WORKER_RESTART_BASE_SECONDS
        logger.error(
            "Background worker '%s' ended unexpectedly (%s); restarting in %.0fs",
            name,
            repr(ended) if ended is not None else "it returned",
            delay,
            exc_info=ended,
        )
        await asyncio.sleep(delay)
        delay = min(delay * 2, WORKER_RESTART_MAX_SECONDS)


def _supervise(
    name: str, start: Callable[[], Awaitable[None]], registers: bool = False
) -> None:
    """Start *start* as a background task kept running (``_keep_running``)."""
    task = asyncio.create_task(_keep_running(name, start, registers), name=name)
    _background_tasks.add(task)
    task.add_done_callback(_on_task_done)


async def _connect_nats(app, client: NATSClient) -> None:
    """
    Connect to NATS, retrying forever, and keep the client on ``app.state``
    (*app* is the FastAPI app or the ``WorkerRuntime``).

    ``connect`` itself waits for a broker that is not up yet; this loop tries
    again when it raises (a setting that names a missing file). The delay
    between attempts starts at ``NATS_CONNECT_BACKOFF_BASE_SECONDS`` and
    doubles up to ``NATS_CONNECT_BACKOFF_MAX_SECONDS``.  Cancelling the task
    (as ``shutdown`` does) interrupts a pending attempt or sleep.
    """
    delay = NATS_CONNECT_BACKOFF_BASE_SECONDS
    attempt = 0
    while True:
        attempt += 1
        try:
            await client.connect()
            break
        except Exception as exc:  # noqa: BLE001 - Keep retrying; the API stays up in degraded mode.
            logger.warning(
                "NATS unavailable (attempt %d: %s). Agent workflow and SSE "
                "streaming are paused; retrying in %.1fs.",
                attempt,
                exc,
                delay,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, NATS_CONNECT_BACKOFF_MAX_SECONDS)

    # Streams must exist before the outbox publishes and the workers consume.
    app.state.jetstream = await client.enable_jetstream()
    app.state.nats_client = client
    app.state.nats_state = NATS_STATE_CONNECTED


async def _connect_nats_and_listen(app, client: NATSClient) -> None:
    """The API's own connection: the requests to the daemon, its heartbeats
    and the live stream."""
    await _connect_nats(app, client)
    if getattr(app.state, "worker_runtime", None) is None:
        # With workers here the task worker binds them, for the API too.
        await bind_daemon_tools(client)
    await _observe_daemon(client)
    # It subscribes and returns; its messages arrive on the client's tasks.
    _supervise("nats_glassroom_listener", lambda: _listen_to_nats(app), registers=True)


async def _connect_nats_and_start_workers(runtime, client: NATSClient) -> None:
    """The workers' own connection, then the workers that need it, once."""
    await _connect_nats(runtime, client)
    await _start_workers(runtime, client)


async def _observe_daemon(client: NATSClient) -> None:
    """The daemon's heartbeats, observed on this process's clock: liveness in
    GET /v1/workspace/status (services/workspace/daemon_liveness.py)."""
    try:
        await daemon_liveness.listen(client)
    except Exception as exc:  # noqa: BLE001 - The request-based check stays as the fallback.
        logger.warning(f"Not observing the daemon's heartbeat: {exc}")


def _engine():
    from database import engine

    return engine


async def _start_workers(runtime, client: NATSClient) -> None:
    """Start the NATS-dependent background workers, at most once per runtime."""
    if getattr(runtime.state, "nats_workers_started", False):
        return
    runtime.state.nats_workers_started = True

    if not getattr(runtime, "with_api", False):
        await _observe_daemon(client)  # with the API, its loop observes for both

    # It subscribes and returns; its messages arrive on the client's tasks.
    registrations = {"agent_worker": lambda: process_agent_tasks(client)}
    workers = {
        "outbox_processor": lambda: process_outbox(client),
        "task_worker": lambda: process_backlog_tasks(client),
        # Sprint integrations the daemon could not take at close (issue #314).
        "integration_retry": lambda: integration_jobs.retry_loop(client, _engine()),
        # After-done and sprint workflows' steps (issue #829 slice 8).
        "workflow_runs": lambda: workflow_runs.worker(client, _engine()),
        # The audit chain's head anchored outside on the Owner's cadence (issue #542).
        "audit_anchor_cadence": lambda: anchor_cadence_loop(_engine()),
        # Work held for the company's run window, released at its boundary (issue #736).
        "run_window_release": lambda: run_window_gate.worker(_engine()),
        # The Owners told before an acknowledgement ends (issue #966).
        "acknowledgement_expiry": lambda: acknowledgement_expiry.worker(_engine()),
        # A company's routines, opened on their schedule (issue #774).
        "routine_scheduler": lambda: routines.worker(_engine()),
    }
    for name, start in registrations.items():
        _supervise(name, start, registers=True)
    for name, start in workers.items():
        _supervise(name, start)

    logger.info(
        "NATS connected — background workers started: %s",
        [*registrations, *workers],
    )


def _start_memory(app, has_vector_memory: bool) -> None:
    """Memory search on pgvector, with the knowledge graph only when enabled.

    The graph is optional (issue #328), on by default: without it the memory
    client works on pgvector alone and graph readers answer "not recorded".
    ``app.state.memory_graph`` says whether the graph is kept. Enabled but not
    reachable yet (it starts slower than the backend), it is tried again in
    the background (``_connect_graph_later``) instead of staying off until a
    restart; the backend never waits for it.
    """
    app.state.memory_client = None
    app.state.memory_graph = False
    driver = None
    if not settings.NEO4J_ENABLED:
        logger.info("Knowledge graph off (NEO4J_ENABLED=false): not recorded.")
    else:
        try:
            driver = get_neo4j_driver()
            ensure_memory_graph_schema(driver)
            app.state.memory_graph = True
            logger.info("Neo4j connected: the knowledge graph is recorded.")
        except Exception as exc:  # noqa: BLE001 - Start in degraded mode if the optional graph fails.
            driver = None
            logger.warning(
                f"Neo4j enabled but unavailable at startup ({exc}). "
                "Trying again in the background; the graph is not recorded meanwhile."
            )
            try:
                task = asyncio.get_running_loop().create_task(
                    _connect_graph_later(app, has_vector_memory),
                    name="memory_graph_connect",
                )
            except RuntimeError:  # no event loop (a synchronous caller)
                task = None
            if task is not None:
                _background_tasks.add(task)
                task.add_done_callback(_on_task_done)
    if has_vector_memory:
        app.state.memory_client = MemoryClient(neo4j_driver=driver)
        _schedule(_reembed_memory_later(app), "memory_reembed")
    else:
        logger.info("No vector_memory table: memory search and store are off.")


def _schedule(coro, name: str) -> None:
    """Run *coro* in the background when there is an event loop; close it otherwise."""
    try:
        task = asyncio.get_running_loop().create_task(coro, name=name)
    except RuntimeError:  # no event loop (a synchronous caller)
        coro.close()
        return
    _background_tasks.add(task)
    task.add_done_callback(_on_task_done)


REEMBED_DELAY_SECONDS = 30.0


async def _reembed_memory_later(app) -> int:
    """Re-embed memories another source embedded, once the proxy is up (#755).

    Vectors from different sources do not compare, and a search compares only
    rows of the query's model, so rows written by the hash vector (or Gemini)
    are written again by the local semantic model when it answers. Best
    effort: a failure is logged and memory keeps working; the next start tries
    again.
    """
    await asyncio.sleep(REEMBED_DELAY_SECONDS)
    client = getattr(app.state, "memory_client", None)
    if client is None:
        return 0
    try:
        count = await asyncio.to_thread(client.reembed_stale)
    except Exception as exc:  # noqa: BLE001 - Re-embedding is optional; memory keeps working.
        logger.warning("Memory re-embedding stopped: %s", exc)
        return 0
    if count:
        logger.info("Memory: %d rows re-embedded with the current model.", count)
    return count


GRAPH_RETRY_SECONDS = 15.0
GRAPH_RETRY_ATTEMPTS = 40  # ten minutes, then the graph stays off until a restart


async def _connect_graph_later(app, has_vector_memory: bool) -> bool:
    """Connect the enabled graph once Neo4j answers; ``True`` when it did."""
    for _ in range(GRAPH_RETRY_ATTEMPTS):
        await asyncio.sleep(GRAPH_RETRY_SECONDS)
        try:
            driver = await asyncio.to_thread(get_neo4j_driver)
            await asyncio.to_thread(ensure_memory_graph_schema, driver)
        except Exception as exc:  # noqa: BLE001 - Keep trying while Neo4j starts.
            logger.debug("Neo4j still unavailable: %s", exc)
            continue
        if has_vector_memory:
            app.state.memory_client = MemoryClient(neo4j_driver=driver)
        app.state.memory_graph = True
        logger.info("Neo4j connected: the knowledge graph is recorded from now on.")
        return True
    logger.warning(
        "Neo4j stayed unavailable for %.0f minutes: the graph is not recorded "
        "until the backend restarts with it reachable.",
        GRAPH_RETRY_SECONDS * GRAPH_RETRY_ATTEMPTS / 60,
    )
    return False


def log_prompt_sections_off() -> None:
    """Warn about ``PROMPT_SECTIONS_OFF``: unknown or required names, and what is off (#443)."""
    from services.loop.worker.prompt_budget import startup_warnings

    for warning in startup_warnings():
        logger.warning(warning)


async def _begin_workers(runtime: WorkerRuntime) -> None:
    """Start every background worker on the runtime's loop: those that need
    only the database now, the others once NATS is connected."""
    _schedule(
        _connect_nats_and_start_workers(runtime, NATSClient(settings.NATS_URL)),
        "nats_workers_connector",
    )

    # Snoozed intake requests come back when their date passes (issue #532).
    from database import engine as intake_engine
    from services.planning.intake_queue import run_intake_janitor

    _supervise("intake_janitor", lambda: run_intake_janitor(intake_engine))

    # SSO domains are looked up in DNS again every SSO_DOMAIN_RECHECK_HOURS.
    from services.platform.sso_domains import nameserver_warning, run_rechecks

    if dns_warning := nameserver_warning():
        logger.warning(dns_warning)
    _supervise("sso_domain_recheck", lambda: run_rechecks(intake_engine))

    # Mapped groups are read from Microsoft Graph or the Google Directory API
    # every SSO_GROUP_SYNC_INTERVAL_MINUTES, off the sign-in path (issue #716).
    from services.platform.sso_directory_sync import run_syncs

    _supervise("sso_directory_sync", lambda: run_syncs(intake_engine))

    # The Support agent needs only the database and the LLM proxy.
    if settings.SUPPORT_AGENT_ENABLED:
        from database import engine
        from services.management.support_agent import run_support_agent

        _supervise("support_agent", lambda: run_support_agent(engine))

    # So does the Reviewer agent, which suggests on other producers' runs.
    if settings.REVIEWER_AGENT_ENABLED:
        from database import engine
        from services.management.reviewer_agent import run_reviewer_agent

        _supervise("reviewer_agent", lambda: run_reviewer_agent(engine))

    # And the Manager agent, which suggests on the inbox (issue #331).
    if settings.MANAGER_AGENT_ENABLED:
        from database import engine
        from services.management.manager_agent import run_manager_agent

        _supervise(
            "manager_agent",
            lambda: run_manager_agent(engine, lambda: runtime.state.nats_client),
        )

        # The client's brief by mail, only where SMTP is configured.
        if settings.SMTP_HOST.strip():
            from services.management.brief_mail import run_brief_mail

            _supervise("manager_brief_mail", lambda: run_brief_mail(engine))


async def _end_workers(runtime: WorkerRuntime) -> None:
    """Cancel the workers and close their connection, on their own loop."""
    await _cancel_background_tasks()
    if runtime.state.nats_client:
        await runtime.state.nats_client.close()


async def startup(app):
    """
    Application startup handler.

    Always succeeds — NATS and Neo4j connection failures are caught and logged
    as warnings, so DB-only endpoints (discovery, init_company, sprint board,
    etc.) remain available even when those services are not yet running.

    Infrastructure clients are stored on ``app.state`` (not module globals) so
    that request handlers only see them after startup completes.  Callers must
    guard against ``None`` before using NATS/Neo4j features.

    NATS is connected by a background task that retries with exponential
    backoff, so a broker that starts after the backend still brings agents up.
    The API's connection serves the requests and ``_listen_to_nats()``, which
    subscribes to ``glassroom.>`` for SSE fanout.

    ``app.state.roles`` says what this process does (``process_roles``; both by
    default). The workers run on a thread and event loop of their own
    (``worker_runtime``), with their own NATS connection, so a database that
    hangs holds them and never the API:
    - ``process_outbox()`` — transactional outbox → NATS publisher.
    - ``process_agent_tasks()`` — NATS consumer → LangGraph runner.
    - ``process_backlog_tasks()`` — NATS consumer → backlog task execution.
    A long-lived worker that ends is logged and started again (``_supervise``).
    """
    logger.info("Initializing Enterprise Backend Components...")
    has_vector_memory = prepare_database()

    # NATS is required for agent workflow and SSE streaming, but the DB-only
    # endpoints (discovery, init_company, sprints, etc.) must remain available
    # even when the NATS broker is not yet running.  ``app.state.nats_client``
    # stays ``None`` until the connection succeeds.
    app.state.nats_client = None
    app.state.nats_state = NATS_STATE_CONNECTING
    app.state.nats_workers_started = False
    app.state.jetstream = False
    app.state.worker_runtime = None
    bind_warning = exposed_bind_warning()
    if bind_warning:
        logger.warning(bind_warning)
    log_prompt_sections_off()
    from removed_settings import removed_settings_in_use

    for warning in removed_settings_in_use(settings):
        logger.warning(warning)
    roles = getattr(app.state, "roles", process_roles.ALL)
    if process_roles.API in roles:
        client = NATSClient(settings.NATS_URL)
        connect_task = asyncio.create_task(
            _connect_nats_and_listen(app, client), name="nats_connector"
        )
        app.state.nats_connect_task = connect_task
        _background_tasks.add(connect_task)
        connect_task.add_done_callback(_on_task_done)
        _start_memory(app, has_vector_memory)
        app.state.llm_client = LLMProxyClient(settings.LLM_PROXY_URL)

    if process_roles.WORKERS in roles:
        runtime = WorkerRuntime(
            _begin_workers, _end_workers, with_api=process_roles.API in roles
        )
        app.state.worker_runtime = runtime
        runtime.start()
    else:
        logger.info(
            "BACKEND_ROLES=api: no background worker runs here. Agents, the outbox "
            "and the schedules need a process running app.worker:app."
        )

    # Credential encryption degrades gracefully like the services above: without
    # a key the backend still runs, but stored credentials are not encrypted.
    if not is_encryption_enabled():
        logger.warning(
            "FERNET_SECRET_KEY is not configured. Project credentials will be "
            "stored unencrypted with a 'plaintext:' prefix. Generate a key with: "
            'python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"'
        )
    if not is_signing_enabled():
        logger.warning(
            "AUDIT_SIGNING_KEY is not configured. Audit rows will be stored with "
            "an 'unsigned:' prefix. Generate a key with: "
            'python -c "import secrets; print(secrets.token_hex(32))"'
        )

    if not is_auth_configured():
        logger.warning(
            "JWT_SECRET_KEY is not configured, or is shorter than its algorithm "
            "needs (32 bytes for HS256). POST /v1/auth/login will return 503 "
            "until it is set."
        )
    from session_cookies import warn_if_insecure

    insecure = warn_if_insecure()
    if insecure:
        logger.warning(insecure)
    from services.producers import github_token
    from services.tools.mcp_policy import startup_warnings

    for warning in github_token.startup_warnings():
        logger.warning(warning)
    for warning in startup_warnings():
        logger.warning(warning)
    if process_roles.API in roles:
        log_capabilities(app)


def log_capabilities(app) -> None:
    """The startup self-check: the effective capability set, names and reasons only (#751)."""
    from services.platform import capabilities

    try:
        capabilities.log_effective(capabilities.from_state(app.state))
    except Exception as exc:  # noqa: BLE001 - A self-check never stops the start.
        logger.warning("Capability self-check failed: %s", exc)


async def _cancel_background_tasks() -> None:
    """Cancel the background tasks of the running loop and wait for them."""
    loop = asyncio.get_running_loop()
    mine = [task for task in list(_background_tasks) if task.get_loop() is loop]
    for task in mine:
        task.cancel()
    if mine:
        await asyncio.gather(*mine, return_exceptions=True)


async def shutdown(app):
    """
    Graceful shutdown: cancel background tasks, then drain the NATS connection.

    Cancelling stored task references ensures the outbox poller and NATS
    listener exit cleanly instead of being killed mid-operation.
    """
    logger.info("Initiating graceful shutdown...")

    await _cancel_background_tasks()
    runtime = getattr(app.state, "worker_runtime", None)
    if runtime is not None:
        await runtime.stop()
    developer_tools.unbind()  # its client and loop end here

    if app.state.nats_client:
        await app.state.nats_client.close()
    logger.info("Shutdown complete.")


async def _listen_to_nats(app):
    """
    Internal NATS subscriber that bridges Glassroom events to SSE queues.

    Subscribes to the wildcard subject ``glassroom.>`` so that any event
    published to ``glassroom.<sprint_id>`` is picked up here.  If a browser
    client has an active SSE connection for that sprint, the raw JSON payload
    is placed on its ``asyncio.Queue`` and flushed to the response stream.
    """
    from routers.agents import publish_sse_event, sse_connections

    async def callback(msg, data=None):
        subject = msg.subject
        if subject.startswith("glassroom."):
            sprint_id = subject.split(".")[1]
            if sprint_id in sse_connections:
                await publish_sse_event(sprint_id, msg.data.decode())

    # A failure is the supervisor's: logged, then subscribed again.
    await app.state.nats_client.subscribe("glassroom.>", callback)
