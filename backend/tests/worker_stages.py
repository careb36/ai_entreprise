"""Point the task worker and its stage modules at a test's engine (ADR 0014).

``task_worker`` is being split into ``services/loop/worker/<stage>.py``; each
stage imports ``engine`` from ``database`` itself, so a test that runs the
worker on its own engine patches every one of them, and a stage never writes
to another database than the rest of the worker. Each stage's pull request
adds its module to ``STAGES``. ``quality_gate`` writes through ``messages``
and ``board_writes`` and opens a session only to read its rework budget
(issue #829 slice 5: one shared, or its own per source).
"""

from __future__ import annotations

from typing import Any

from models import TaskWorkflowRun, WorkflowBinding, WorkflowDefinition
from services.loop import task_worker
from services.loop.worker import (
    board_writes,
    close,
    deliver,
    execute,
    intake,
    messages,
    procedures_round,
    prompt,
    qa_review,
    quality_gate,
    record,
    review,
    review_hold,
    standards_round,
    task_run,
)
from sqlalchemy.engine import Engine

STAGES = (
    task_worker,
    messages,
    board_writes,
    prompt,
    record,
    deliver,
    execute,
    close,
    procedures_round,
    review,
    qa_review,
    quality_gate,
    review_hold,
    intake,
    task_run,
    standards_round,
)


def use_engine(monkeypatch: Any, engine: Any) -> None:
    """``monkeypatch.setattr(<module>, "engine", engine)`` for the worker and each
    stage, and the tables the worker reads a task's pinned workflow from
    (issue #829, slice 3), which the shared engine does not create itself."""
    for module in STAGES:
        monkeypatch.setattr(module, "engine", engine)
    if isinstance(engine, Engine):
        for table in (
            WorkflowDefinition.__table__,
            WorkflowBinding.__table__,
            TaskWorkflowRun.__table__,
        ):
            table.create(engine, checkfirst=True)
