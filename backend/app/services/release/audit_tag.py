"""The audit chain's head as a signed tag in the customer's repository, at sprint close (issue #830).

``docs/archive/design/AUDIT_ANCHORS.md``, the ``git_tag`` anchor. When a sprint
closes, the loop emits ``sprint.closed`` (``platform.hooks``) and ``install``
registers ``on_sprint_closed`` for it, as the sprint's integration does. For a
company whose Owner turned ``git_tag`` on (and anchors on), the chain's head
at that moment is sent to the daemon as ``workspace.git.tag``: the daemon
signs an annotated tag ``fabrique/audit/<seq>`` whose message is the
statement, with the SSH key the customer's git config names, in the
company's project folder (``vscode-daemon/git_audit_tag.py``, PROTOCOL.md
§5.14).

The backend takes nothing from the answer on the daemon's word:
``audit_anchors.record_git_tag`` recomputes the tag's id from its bytes,
rebuilds the statement from its own row and checks the signature with a
public key the Owner registered. Whatever the outcome it is one anchor row:
``verified``, or ``failed`` with the reason (``not_configured``: the
customer has no signing set up; the daemon did not answer, refused, or does
not announce the subject; the signature does not verify), which the
coverage shows as undelivered, never as covering anything.

Release is the context that asks the daemon for what leaves the factory and
records it in the platform's anchors; it never holds the sprint back: the
tag is taken in the background, after the close is committed.
"""

from __future__ import annotations

import asyncio
from typing import Any

from logging_config import logger
from models import AuditAnchor, Sprint
from sqlmodel import Session

from services.platform import audit_anchors, hooks
from services.release.integration import _project_path
from services.workspace import daemon_liveness, workspace_daemon

SUBJECT = "workspace.git.tag"
TIMEOUT_SECONDS = 90.0
_RUNNING: set[asyncio.Task] = set()


def _wanted(session: Session, company_id: int) -> bool:
    settings = audit_anchors.settings_for(session, company_id)
    return bool(settings and settings.enabled and settings.git_tag)


async def _ask(
    nats_client: Any, request: dict[str, Any]
) -> tuple[dict | None, str | None]:
    """The daemon's answer, or why there is none."""
    if daemon_liveness.announces(SUBJECT) is False:
        return None, f"the workspace daemon does not announce {SUBJECT}"
    try:
        return await workspace_daemon.daemon_request(
            nats_client, SUBJECT, request, TIMEOUT_SECONDS
        ), None
    except workspace_daemon.DaemonUnavailable as exc:
        return None, f"no_answer: the workspace daemon did not answer ({exc})"
    except workspace_daemon.DaemonError as exc:
        return None, f"refused: {exc.status} {exc.message}"


async def tag_after_close(
    nats_client: Any, engine: Any, sprint_id: int, reason: str = "sprint_close"
) -> AuditAnchor | None:
    """Take the sprint's company's ``git_tag`` anchor; the anchor recorded, or None when none is due."""
    with Session(engine) as session:
        sprint = session.get(Sprint, sprint_id)
        if sprint is None or not _wanted(session, sprint.company_id):
            return None
        company_id = sprint.company_id
        root = _project_path(session, company_id)
        taken = audit_anchors.git_tag_request(session, company_id, root or "")
    if taken is None:
        return None
    at, anchored_at, request = taken
    if root:
        reply, problem = await _ask(nats_client, request)
    else:
        reply, problem = None, "no_project: the company has no project folder"
    with Session(engine) as session:
        anchor = audit_anchors.record_git_tag(
            session, company_id, at, anchored_at, reply, problem=problem, reason=reason
        )
        session.commit()
        if anchor is not None:
            session.refresh(anchor)
            session.expunge(anchor)
    if anchor is not None and anchor.status != "verified":
        logger.info(
            "Sprint %s: git tag anchor at %s not taken: %s",
            sprint_id,
            at[0],
            anchor.error,
        )
    return anchor


async def _in_background(nats_client: Any, engine: Any, sprint_id: int) -> None:
    try:
        await tag_after_close(nats_client, engine, sprint_id)
    except Exception as exc:  # noqa: BLE001 - An anchor never holds a closed sprint back.
        logger.warning("Sprint %s: git tag anchor failed: %s", sprint_id, exc)


def on_sprint_closed(*, nats_client: Any, engine: Any, sprint_id: int) -> None:
    """The ``sprint.closed`` handler: the tag is taken in the background."""
    try:
        task = asyncio.get_running_loop().create_task(
            _in_background(nats_client, engine, sprint_id)
        )
    except RuntimeError as exc:  # No event loop: nothing to run it on.
        logger.warning("Sprint %s: git tag anchor not started: %s", sprint_id, exc)
        return
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)


def install() -> None:
    """Take a ``git_tag`` anchor when a sprint closes (idempotent)."""
    hooks.on(hooks.SPRINT_CLOSED, on_sprint_closed)
