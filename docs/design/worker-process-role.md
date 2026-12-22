# Decision: the background workers have their own event loop, and may have their own process

## Status

Accepted (2026-12-22), issue #1001. In the format of an ADR, but not in `docs/adr/`: that folder holds only the decisions of the architecture record (`docs/architecture/architecture.json`), which the self-hosting runs render and compare.

## Context

One process ran the HTTP API and every background loop on one asyncio event loop. The loops use synchronous database sessions between awaits (the outbox, the review cycle, the integration retry). While one of those queries waited, nothing else ran: with `outbox_events` locked, or Postgres stopped, `/health/live` did not answer within 6 s, and a liveness probe that reads it restarts a healthy process. Python's documentation says blocking code must not be called from the event loop's thread, and that asyncio objects are not thread safe ([Developing with asyncio](https://docs.python.org/3/library/asyncio-dev.html)).

Several replicas could already run side by side: `task.assign` is a JetStream durable consumer, outbox rows are taken with `SKIP LOCKED`, and the cycles hold Postgres advisory locks. What was missing was a process that only runs workers.

## Decision

1. **The workers have a thread and an event loop of their own in every process** (`backend/app/worker_runtime.py`), with their own NATS connection and thread pool. The API's loop runs requests, the live stream and the daemon's heartbeats. The outbox also takes its queries off the workers' loop, with a lock and a statement timeout. New Postgres connections give up on a host that is gone.
2. **A process has roles**, `api` and `workers`, named by `BACKEND_ROLES` (`backend/app/process_roles.py`). `app.main:app` serves the API and, by default, the workers too. `app.worker:app` runs the workers alone and serves only its health and metrics. A value an entry point cannot serve stops its start.
3. **The default is one process.** The split is opt-in: `BACKEND_ROLES=api` and the compose profile `workers`.
4. **What the two share goes through Postgres or NATS**, never through memory. The tables below are the inventory.

This is the process model of the [Twelve-Factor App](https://12factor.net/concurrency): a process type per kind of work, one image, configuration from the environment, state in backing services (factors III, VI, VIII, IX). It also allows threads inside a process, which is what the default uses.

### Every loop, and what stops it running twice

| Loop | Guard |
|---|---|
| Task worker | JetStream durable consumer, the task's advisory lock, a conditional claim from `todo` |
| Queued deliveries' results | JetStream durable consumer |
| Review cycle, sprint close | advisory locks `review-cycle`, `sprint-close` |
| Outbox | `FOR UPDATE SKIP LOCKED`, and `Nats-Msg-Id` for a repeat |
| Integration retry | advisory lock `sprint-integration` |
| Workflow runs | a lease taken by conditional update |
| Run window, acknowledgements, anchors, intake, SSO checks and sync, Support, Reviewer, Manager, brief mail | an advisory lock each |
| Routines | a conditional update per occurrence |
| Agent graph kickoff (`workspace.generate`) | **was none: every process ran it.** Now a queue group, one process per kickoff |

### State in memory that the API and the workers shared

| State | Handled by |
|---|---|
| Reviews in flight (`in_flight`), read by the Live page | the review holds an advisory lock (`task-review`) that the API reads; a task's run already held one |
| Handlers of database sessions and `sprint.closed` | `event_handlers.install`, called by both entry points |
| Daemon heartbeats (`daemon_liveness`), read by every route that asks the daemon | each process observes them itself |
| Integration lock (`asyncio.Lock`), taken by the workers and by the integration routes | one per event loop, with the advisory lock between loops |
| Tools' long results (`result_spill`) | kept for one run, read by the process that runs it: the task worker's or an author's |
| Live stream queues and recent events | only in the API, fed from NATS |
| The tools' way to the daemon (`developer_tools._bridge`), used by the task worker **and by the authors a request starts**: the sprint plan, the specification and the architecture read the project through it | bound by the task worker where there is one, and by the API's connector in a process without workers (`intake.bind_daemon_tools`) |
| The Manager agent's way to the daemon (`manager_observe._bridge`) and its last credit check | only the agent's own cycle uses them; a person's override of its decision changes records and never asks the daemon |
| Owner actions running in process | only in the API, which starts and checks them |
| Re-queue cooldown, failure counts, code graph syncs, related code, project instructions | only in the workers: no route reaches them |
| Workspace trees, provider metadata, warnings already logged | caches: each process fills its own |
| Rate limits, sign-in throttle | only in the API |

## Alternatives

- **`asyncio.to_thread` at each query.** Right for one query, and the outbox does it. The review cycle passes one session through some twenty async functions; each call would have to be found and kept found, and one missed call brings the problem back.
- **An async database driver.** Every model access and test changes. Nothing here prevents it later.
- **Two processes by default.** Every installation would change on upgrade, and one that did not start the second process would have no agents.
- **A task queue (Celery, Dramatiq, arq).** JetStream already stores and shares the work; a second broker would add a dependency and no guarantee.

## Consequences

- A hung database stops the agents, not the API's health. `/health` names the workers' state: `running`, `stalled`, `stopped` or `elsewhere`.
- A process with both roles opens two NATS connections.
- An integration a person asks for while the workers run one of the same sprint gets a 409, as it already did with several replicas; in one process it used to wait.
- An API started with `BACKEND_ROLES=api` and no worker process has no agents. It says so in its log and in `/health`.
- **Closed since:** request handlers and `current_user_if_required` also queried the database on the API's loop. See below.

## Amendment: the requests' queries leave the API's loop too

One request that waited for the database still held `/health/live`. Now:

1. **A route or a dependency that uses the database is a `def`.** FastAPI runs it in AnyIO's thread pool ([Concurrency and async / await](https://fastapi.tiangolo.com/async/)). What it must await goes back to the loop with `off_loop.on_loop` (AnyIO's `from_thread.run`), so a session is used by one thread at a time, as SQLAlchemy asks ([Is the Session thread-safe?](https://docs.sqlalchemy.org/en/20/orm/session_basics.html#is-the-session-thread-safe-is-asyncsession-safe-to-share-in-concurrent-tasks)). The alternative, an `async def` that sends each query to a thread, was rejected: an attribute read after a commit is a query too, and nothing in the code shows it.
2. **Bulkhead.** 15 slots, taken on the loop before the session, are what makes AnyIO's 40 threads and the pool's 25 connections fit: without them, requests that hold a connection wait for a thread, and those with the threads wait for a connection.
3. **Every wait ends.** The outbox's statement timeout (30 s) applies to a request's transactions. Its lock timeout (5 s) does not: the outbox tries again by itself, a person would lose their work. A stopped server cannot cancel, so after 35 s of silence the socket is shut from this side; libpq has no read timeout of its own.
4. **It is held** by a static check with no list of exceptions and by a guard over every request the test suite makes.

What it costs: handlers of one process now run at the same time, as they already did across replicas and in the handlers that were `def`. What two of them must not do together needs a lock or a constraint in Postgres, never the loop.
