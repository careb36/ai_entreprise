"""The bus as a process's ``/health`` shows it, from ``app.state`` or the
workers' state (``worker_runtime.WorkerRuntime.state``)."""

from typing import Any

import nats_auth


def nats_state(state: Any) -> str:
    """The client's own state once it connected (``disconnected`` while it
    reconnects), else the startup connector's."""
    client = getattr(state, "nats_client", None)
    return getattr(client, "state", None) or getattr(state, "nats_state", "connecting")


def nats_health(state: Any) -> dict[str, Any]:
    """State, JetStream, authentication and TLS; no secret."""
    client = getattr(state, "nats_client", None)
    security = getattr(client, "security", None) or nats_auth.describe()
    connection = getattr(client, "nc", None)
    return {
        "state": nats_state(state),
        "connected": bool(getattr(connection, "is_connected", connection is not None)),
        "jetstream": bool(getattr(state, "jetstream", False)),
        "authenticated": bool(security.get("authenticated")),
        "tls": bool(security.get("tls")),
    }
