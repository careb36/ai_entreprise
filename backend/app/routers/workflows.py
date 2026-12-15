"""A task's workflow, read-only (``docs/WORKFLOWS.md``, slice 1; issue #829).

- ``GET /v1/tasks/{id}/workflow`` (Viewer): the definition that applies to
  the task (with nothing configured, the built-in for its kind or the
  built-in default, which equal today's loop), its sha256 computed by the
  backend, the validator's reading, the budgets the loop applies and what
  the task used, each step's state in the task's latest attempt with the
  events, runs and Verification it rests on, and the terminal guard's
  reading (``services/loop/workflow_view.py``).

Nothing here writes: definitions, activation and bindings are later slices.
"""

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException
from models import BacklogItem, Sprint, User
from services.loop import workflow_view
from sqlmodel import Session

router = APIRouter(prefix="/v1", tags=["Workflows"])


@router.get("/tasks/{task_id}/workflow")
async def task_workflow(
    task_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    item = session.get(BacklogItem, task_id)
    sprint = session.get(Sprint, item.sprint_id) if item is not None else None
    if item is None or sprint is None:
        raise HTTPException(status_code=404, detail="Task not found")
    require_company_role(session, user, sprint.company_id, "Viewer")
    return await workflow_view.task_workflow(session, item, sprint)
