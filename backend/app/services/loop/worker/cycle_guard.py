"""One task that fails never stops the review cycle (``review``, ``intake``).

The cycle serves every company in one round, so an error on one task or one
sprint stays its own: the session is rolled back, the error is logged with
its traceback and what it was about, and the round goes on, the dispatch of
the ``todo`` tasks included.

- ``task_step`` guards one step on one task. A task whose step fails
  ``FAILURE_LIMIT`` rounds in a row is blocked for a person ("manual triage",
  as ``replicas.CRASH_LOOP_NOTE`` does), with the error on its board, instead
  of being tried for ever. An outage of NATS or the database is not the
  task's failure: it is logged and never counted.
- ``stage`` guards what belongs to no task: a stage's own query, one sprint's
  close.

The counts are this process's, by step and task; a step that succeeds clears
its own.
"""

import contextlib
from collections.abc import AsyncIterator, Iterator
from typing import Any

import nats.errors
from logging_config import setup_logger
from models import BacklogItem
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlmodel import Session

from services.contracts import text_codes
from services.platform.glassroom import publish_glassroom
from services.tasks import task_events

logger = setup_logger("fabrique-task-worker")

FAILURE_LIMIT = 3
# Failed rounds in a row, by step and task id.
FAILURES: dict[tuple[str, int], int] = {}
# What says the platform is down, not that the task is wrong.
OUTAGES = (
    nats.errors.Error,
    OperationalError,
    InterfaceError,
    ConnectionError,
    TimeoutError,
)
# The statuses the cycle works on: a step that failed after the task moved on
# (a notice after its approval) does not take it back.
_IN_THE_CYCLE = ("in_review", "blocked", "todo")


class Outcome:
    """What ``task_step`` tells its caller after the block."""

    error: Exception | None = None

    @property
    def nats_down(self) -> bool:
        return isinstance(self.error, nats.errors.Error | ConnectionError)


def _reset(session: Session) -> None:
    """Leave *session* usable for the next task, its connection dropped if need be."""
    try:
        session.rollback()
    except Exception:  # A broken connection: the next use opens another.
        logger.exception("Rollback failed; connection dropped")
        session.invalidate()


def _summary(exc: Exception) -> str:
    lines = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {lines[0][:300]}" if lines else type(exc).__name__


def _block(session: Session, item_id: int, step: str, exc: Exception) -> Any:
    """The task blocked for a person; what its Glassroom event needs, or
    nothing when it is no longer the cycle's."""
    item = session.get(BacklogItem, item_id)
    if item is None or item.status not in _IN_THE_CYCLE:
        return None
    task_events.record(
        session,
        item,
        "blocked",
        task_events.SYSTEM,
        status="blocked",
        text=text_codes.say(
            "worker.platform_failed",
            f"The platform failed {FAILURE_LIMIT} times in a row on this task's "
            f"{step} ({_summary(exc)}); blocked for manual triage. The backend's "
            "log has the traceback.",
            quote=_summary(exc),
            count=FAILURE_LIMIT,
            step=step,
        ),
        payload={"step": step, "error": type(exc).__name__},
        flags={"explicit_block": True, "needs_person": True, "retryable": False},
    )
    session.commit()
    return item.sprint_id, item.title


@contextlib.asynccontextmanager
async def task_step(
    session: Session, nats_client: Any, step: str, item_id: int
) -> AsyncIterator[Outcome]:
    """Run the block as *step* of task *item_id*; an error in it ends here."""
    outcome = Outcome()
    key = (step, item_id)
    try:
        yield outcome
    except Exception as exc:
        outcome.error = exc
        _reset(session)
        if isinstance(exc, OUTAGES):
            logger.exception("Review cycle: %s of item=%s not done", step, item_id)
            return
        FAILURES[key] = FAILURES.get(key, 0) + 1
        logger.exception(
            "Review cycle: %s of item=%s failed (%d in a row)",
            step,
            item_id,
            FAILURES[key],
        )
        if FAILURES[key] >= FAILURE_LIMIT:
            await _hand_to_a_person(session, nats_client, step, item_id, exc)
    else:
        FAILURES.pop(key, None)


async def _hand_to_a_person(
    session: Session, nats_client: Any, step: str, item_id: int, exc: Exception
) -> None:
    try:
        blocked = _block(session, item_id, step, exc)
    except Exception:
        # Its record cannot be written either: every round logs both errors.
        _reset(session)
        logger.exception("Review cycle: item=%s could not be blocked", item_id)
        return
    FAILURES.pop((step, item_id), None)
    if blocked is None:
        return
    logger.warning("Blocked item=%s for a person: its %s keeps failing", item_id, step)
    sprint_id, title = blocked
    await publish_glassroom(
        nats_client,
        sprint_id,
        {
            "type": "error",
            "semantic_type": "task.blocked",
            "source": "task_worker",
            "agent": "System",
            "role": "System",
            "task_id": item_id,
            "task_status": "blocked",
            "phase": "review_cycle",
            "task": title,
            "message": f"❌ Task failed: {_summary(exc)}",
            "message_key": "glassroom.events.failed",
            "message_params": {"error": _summary(exc)},
        },
    )


@contextlib.contextmanager
def stage(name: str, session: Session | None = None) -> Iterator[None]:
    """Run the block as the cycle's stage *name*; an error in it ends here."""
    try:
        yield
    except Exception:
        if session is not None:
            _reset(session)
        logger.exception("Review cycle: %s failed; the round goes on", name)
