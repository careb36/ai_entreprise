"""
The background workers without the API (docs/design/worker-process-role.md, issue #1001).

Started from the backend's image beside an API process that runs with
``BACKEND_ROLES=api``::

    uvicorn app.worker:app --host 0.0.0.0 --port 8001

It serves its own health and metrics and nothing else. It never migrates the
schema unless ``DB_AUTO_UPGRADE`` says so: it refuses a database behind the
code and is started again until the API's process has migrated it.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import event_handlers
import process_roles
import worker_runtime
from bus_health import nats_health, nats_state
from config import settings
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from lifecycle import shutdown, startup
from metrics import setup_metrics
from services.platform import readiness

event_handlers.install()


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    application.state.roles = process_roles.of_worker_process(settings.BACKEND_ROLES)
    await startup(application)
    try:
        yield
    finally:
        await shutdown(application)


app = FastAPI(
    lifespan=lifespan,
    title="Fabrique background workers",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
setup_metrics(app)


@app.get("/health")
async def health_check(request: Request):
    """This process, its workers and their bus; always 200."""
    state = request.app.state
    return {
        "status": "healthy",
        "timestamp": datetime.now(UTC).replace(tzinfo=None).isoformat(),
        "roles": sorted(state.roles),
        "workers": worker_runtime.health_of(state),
        "nats": nats_health(state.worker_runtime.state),
    }


@app.get("/health/live")
async def liveness_check(request: Request):
    """503 once the workers' thread has ended, which a restart repairs. A
    stalled one stays alive: a restart does not repair its database."""
    if request.app.state.worker_runtime.alive():
        return {"status": "alive"}
    return JSONResponse({"status": "stopped"}, status_code=503)


@app.get("/health/ready")
async def readiness_check(request: Request):
    """Whether the workers can work now: 503 while Postgres does not answer, the
    schema is behind the code, or the workers' loop is stalled or stopped."""
    state = request.app.state
    result = await readiness.check()
    workers = worker_runtime.health_of(state)
    ready = (
        result["status"] == readiness.READY
        and workers["state"] == worker_runtime.RUNNING
    )
    if not ready and "reason" not in result:
        result = {
            **result,
            "status": readiness.NOT_READY,
            "reason": f"workers_{workers['state']}",
        }
    return JSONResponse(
        {**result, "workers": workers, "nats": nats_state(state.worker_runtime.state)},
        status_code=200 if ready else 503,
    )
