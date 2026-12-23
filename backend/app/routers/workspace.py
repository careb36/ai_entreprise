"""
Workspace router — the developer's machine, as seen by the workspace daemon.

The folder picker and the project check in "New company" use these endpoints.
They relay to the daemon running on the user's computer (macOS, Linux or
Windows), so the paths are that computer's own: the backend's container does
not need to see the user's disk.
"""

from auth_policy import (
    current_user_if_required,
    require_authenticated,
    require_folder_access,
)
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from models import User
from off_loop import on_loop
from services.contracts import refusals
from services.workspace import daemon_liveness
from services.workspace.workspace_daemon import (
    BROWSE_TIMEOUT_SECONDS,
    DAEMON_UNAVAILABLE_DETAIL,
    DaemonError,
    DaemonIncompatible,
    DaemonUnavailable,
    daemon_presence,
    daemon_request,
    inspect_project,
    without_snapshot,
)
from sqlmodel import Session

router = APIRouter(prefix="/v1/workspace", tags=["Workspace"])


def _nats(request: Request):
    return getattr(request.app.state, "nats_client", None)


def _raise_for(exc: Exception):
    if isinstance(exc, DaemonIncompatible):
        raise HTTPException(status_code=503, detail=refusals.of(exc))
    if isinstance(exc, DaemonUnavailable):
        raise HTTPException(status_code=503, detail=DAEMON_UNAVAILABLE_DETAIL)
    if isinstance(exc, DaemonError):
        raise HTTPException(status_code=exc.status, detail=exc.message)
    raise exc


@router.get("/status")
async def workspace_status(
    request: Request,
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Whether a workspace daemon is connected, absent, unknown or incompatible, and where.

    ``state`` is ``connected``, ``absent`` (nothing listens), ``unknown``
    (NATS unreachable, no answer in time, or an error reply) or
    ``incompatible`` (it answers with a protocol this backend does not
    speak), with ``reason``; ``connected`` stays for older clients.
    ``protocol`` compares the version the daemon reports with the range this
    backend supports; ``heartbeat`` is when the backend last observed a
    heartbeat, on its own clock; ``liveness`` is decided from the heartbeat,
    or from this request when no heartbeat was ever observed (an older
    daemon). What the daemon says about itself is under
    ``reported_by_daemon`` (``host`` repeats it for older clients).
    """
    require_authenticated(user)
    presence = await daemon_presence(_nats(request))
    status = presence["status"] or {}
    heartbeat = daemon_liveness.liveness()
    protocol = presence.get("protocol")
    if protocol is None and heartbeat["daemons"]:
        # No answer to this request: what the last heartbeat reported.
        protocol = daemon_liveness.compatibility(
            heartbeat["daemons"][0]["reported_by_daemon"]
        )
    if heartbeat["state"] != "not_observed":
        liveness = {"state": heartbeat["state"], "source": "heartbeat"}
    else:
        answered = {"connected": "online", "incompatible": "online"}
        liveness = {
            "state": answered.get(presence["state"])
            or ("offline" if presence["state"] == "absent" else "unknown"),
            "source": "request",
        }
    reported = ("host", "version", "daemon_id", "protocol_version", "protocol_min")
    return {
        "connected": presence["state"] == "connected",
        "state": presence["state"],
        "reason": presence["reason"],
        "host": status.get("host"),
        # The daemon's dependency cache: allowed, and the projects quarantined.
        "sandbox_cache": status.get("sandbox_cache"),
        # Its environment volume (#315): allowed, and the projects quarantined.
        "sandbox_environment": status.get("sandbox_environment"),
        # What the daemon's operator allows (PROTOCOL.md §5.19): the folders it
        # works in, host mode, the variables it passes; null from an older one.
        "project_roots": status.get("project_roots"),
        "host_mode": status.get("host_mode"),
        "sandbox_variables": status.get("sandbox_variables"),
        "jetstream": bool(getattr(request.app.state, "jetstream", False)),
        "protocol": protocol,
        "heartbeat": heartbeat,
        "liveness": liveness,
        "reported_by_daemon": {k: status.get(k) for k in reported} if status else None,
    }


@router.get("/browse")
def browse_folders(
    request: Request,
    path: str | None = Query(default=None),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Sub-folders of *path* (default: the home folder) on the daemon's machine."""
    require_folder_access(session, user)
    try:
        return on_loop(
            daemon_request,
            _nats(request),
            "workspace.browse",
            {"path": path} if path else {},
            BROWSE_TIMEOUT_SECONDS,
        )
    except (DaemonUnavailable, DaemonError) as exc:
        _raise_for(exc)


@router.get("/inspect")
def inspect_folder(
    request: Request,
    path: str = Query(..., min_length=1),
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Canonical path, existence and git remote/branch of a project folder."""
    require_folder_access(session, user)
    try:
        project = on_loop(inspect_project, _nats(request), path)
    except (DaemonUnavailable, DaemonError) as exc:
        _raise_for(exc)
    return without_snapshot(project)
