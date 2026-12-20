"""Workflow bindings: which work workflow a ``todo`` column runs, per task
kind (``docs/WORKFLOWS.md`` §3.5, §4 and §7.5, slice 5; issue #829).

- **A binding** names a work workflow by name for a ``todo`` column (the
  status's own, ``board_column_id`` None, or a custom one) and, optionally,
  a task kind. The version in force is the name's active one, so activating
  a new version moves every binding of the name to it, for tasks started
  after the activation (§3.5). ``slot`` is the binding point the backend
  computes, unique per company: one binding per point, a NULL column or
  kind included. Since slice 8 the ``done`` point takes an after-done
  workflow, for a kind or any, and the sprint's close (``sprint_close``) a
  sprint workflow, for no column and no kind (``resolve_point``). A task
  closing ``done`` lands in the status's own column, so a ``done`` binding
  names that column: a custom ``done`` column is a view a Manager moves
  cards into, and a move between columns of one status runs nothing (I11).
  An after-done or sprint workflow runs only where a binding names it.
- **Who** (§9 decision 2, I4): a binding is an activation, so only a
  signed-in human Owner binds or unbinds; the router refuses an API token
  and every other role, and ``change_workflow`` stays in
  ``manager_policy.ALWAYS_ESCALATE``. Each change is audited
  (``workflow_bound``, ``workflow_unbound``) in its transaction.
- **Resolution** (``resolve``, read by ``workflow_engine`` at the claim),
  most specific first: the binding for ``(column, kind)``, then ``(column,
  any kind)`` (never for QA's test-writing kind, whose built-in differs),
  then the company's unbound active versions by kind (slice 3's rule), then
  the built-in. A binding whose workflow has no active version yet (bound
  before its first activation) is not in force and resolution goes on.
- **The column a task runs under** is the one it was claimed from: the
  event writer names the custom column a status change takes a card out of
  (``left_board_column_id``, ``tasks/task_events.record``), so the claim
  that moves a card from ``todo`` to ``in_progress`` records it atomically.
  Only this module reads that field or a card's placement; the worker,
  gates and readers read the status (I11).
- **Guards.** A column a binding names cannot be removed
  (``board_columns.remove``, 409 ``column_bound``), and a workflow a binding
  names cannot be deactivated (``workflow_definitions.deactivate``, 409
  ``workflow_bound``): unbind first. A binding's kind must fit the
  workflow's ``applies_to``. Unbinding a name whose active version would
  then apply company-wide to a kind another unbound version already covers
  is refused (``kind_taken``): one configuration in force per kind.

Taken from Aixle Flow (Apache 2.0), read as data only: one binding per
column, and no retiring a definition that is still bound.
"""

from __future__ import annotations

from typing import Any

from models import BacklogItem, BoardColumn, TaskEvent, WorkflowBinding
from models import WorkflowDefinition as Definition
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from services.contracts import workflow_validation, workflows
from services.platform.agent_service import AgentService

TODO = "todo"
DONE = "done"
SPRINT_CLOSE = "sprint_close"
# Each binding point and the lifecycle of the workflow it takes (slice 8).
LIFECYCLE_OF = {
    TODO: workflows.WORK,
    DONE: workflows.AFTER_DONE,
    SPRINT_CLOSE: workflows.SPRINT_CLOSE,
}
OWN, ANY = "own", "*"
ACTIVE = "active"
TOKEN = "api-token:"
# The payload field of the event that took a card out of a custom column.
LEFT_COLUMN = "left_board_column_id"


class BindingRefused(ValueError):
    def __init__(self, status: int, reason: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = {"reason": reason, "detail": detail}


def slot_of(point: str, column_id: int | None, kind: str | None) -> str:
    """The binding point, as the unique key stores it."""
    return f"{point}:{OWN if column_id is None else column_id}:{kind or ANY}"


def listing(session: Session, company_id: int) -> list[WorkflowBinding]:
    return list(
        session.exec(
            select(WorkflowBinding)
            .where(WorkflowBinding.company_id == company_id)
            .order_by(WorkflowBinding.id)  # type: ignore[arg-type]
        ).all()
    )


def by_id(session: Session, binding_id: int) -> WorkflowBinding | None:
    return session.get(WorkflowBinding, binding_id)


def of_name(session: Session, company_id: int, name: str) -> list[WorkflowBinding]:
    return [b for b in listing(session, company_id) if b.workflow_name == name]


def naming_column(session: Session, column_id: int) -> list[WorkflowBinding]:
    return list(
        session.exec(
            select(WorkflowBinding).where(WorkflowBinding.board_column_id == column_id)
        ).all()
    )


def column_of_claim(event: TaskEvent | None) -> int | None:
    """The custom column the claim took the card out of; None: the own one."""
    payload = getattr(event, "payload", None)
    value = payload.get(LEFT_COLUMN) if isinstance(payload, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def column_of_card(item: BacklogItem) -> int | None:
    """The custom column a card not started sits in; None: the own one."""
    return item.board_column_id


def _kind_of(row: Definition) -> str | None:
    applies = (row.graph or {}).get("applies_to")
    return applies.get("kind") if isinstance(applies, dict) else None


def kind_fits(binding_kind: str | None, workflow_kind: str | None) -> bool:
    """A workflow for one kind binds only for that kind; one for any kind
    binds for any kind but QA's test-writing one, whose built-in differs."""
    if workflow_kind is not None:
        return binding_kind == workflow_kind
    return binding_kind != workflows.ACCEPTANCE_TESTS_KIND


def active_of(session: Session, company_id: int, name: str) -> Definition | None:
    return session.exec(
        select(Definition).where(
            Definition.company_id == company_id,
            Definition.name == name,
            Definition.status == ACTIVE,
        )
    ).first()


def unbound_active(
    session: Session, company_id: int, *, also_bound: str | None = None
) -> list[Definition]:
    """The active work versions no binding names (slice 3's rule applies
    them by kind); *also_bound* is left out as if it were bound."""
    bound = {b.workflow_name for b in listing(session, company_id)}
    if also_bound is not None:
        bound.add(also_bound)
    rows = session.exec(
        select(Definition).where(
            Definition.company_id == company_id,
            Definition.lifecycle == workflows.WORK,
            Definition.status == ACTIVE,
        )
    ).all()
    return [r for r in rows if r.name not in bound]


def resolve(
    session: Session, company_id: int, column_id: int | None, kind: str | None
) -> tuple[WorkflowBinding, Definition] | None:
    """The binding in force for a task of *kind* claimed from *column_id*,
    with its active version; None when no binding applies."""
    slots = [slot_of(TODO, column_id, kind)] if kind else []
    if kind != workflows.ACCEPTANCE_TESTS_KIND:
        slots.append(slot_of(TODO, column_id, None))
    for slot in slots:
        binding = session.exec(
            select(WorkflowBinding).where(
                WorkflowBinding.company_id == company_id, WorkflowBinding.slot == slot
            )
        ).first()
        if binding is None:
            continue
        row = active_of(session, company_id, binding.workflow_name)
        if row is not None and row.lifecycle == workflows.WORK:
            return binding, row
    return None


def resolve_point(
    session: Session, company_id: int, point: str, kind: str | None = None
) -> tuple[WorkflowBinding, Definition] | None:
    """The binding in force at the ``done`` point for a task of *kind*, or at
    the sprint's close, with its active version; None: nothing runs there."""
    slots = [slot_of(point, None, kind)] if kind and point == DONE else []
    if kind != workflows.ACCEPTANCE_TESTS_KIND or point != DONE:
        slots.append(slot_of(point, None, None))
    for slot in slots:
        binding = session.exec(
            select(WorkflowBinding).where(
                WorkflowBinding.company_id == company_id, WorkflowBinding.slot == slot
            )
        ).first()
        if binding is None:
            continue
        row = active_of(session, company_id, binding.workflow_name)
        if row is not None and row.lifecycle == LIFECYCLE_OF[point]:
            return binding, row
    return None


def _audit(session: Session, binding: WorkflowBinding, by: str, action: str):
    AgentService().audit_interaction(
        session=session,
        company_id=binding.company_id,
        interaction_id=f"company:{binding.company_id}:workflows",
        agent_id=by if by.startswith(TOKEN) else f"human:{by}",
        action=action,
        details={"company_id": str(binding.company_id), "binding_id": binding.id},
        result={
            "point": binding.point,
            "column_id": binding.board_column_id,
            "kind": binding.kind,
            "workflow": binding.workflow_name,
        },
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def _column(
    session: Session, company_id: int, column_id: int | None, point: str
) -> None:
    if column_id is None:
        return
    if point == SPRINT_CLOSE:
        raise BindingRefused(
            422, "column_invalid", "the sprint's close is bound with no column"
        )
    column = session.get(BoardColumn, column_id)
    if column is None or column.company_id != company_id:
        raise BindingRefused(404, "column_not_found", "Column not found")
    if point == DONE:
        raise BindingRefused(
            409,
            "column_not_landing",
            "a task closing done lands in the done status's own column; a custom "
            "done column is a view a Manager moves cards into, and a move between "
            "columns of one status runs nothing (I11): bind the done point with "
            "no column",
        )
    if column.status != TODO:
        raise BindingRefused(
            409,
            "column_not_todo",
            "a column binding names a todo column; a column of "
            f"{column.status} is a view over its status (I11)",
        )


def _workflow(session: Session, company_id: int, name: str, point: str) -> Definition:
    """The version a binding of *name* is checked against: the active one,
    else the latest draft (a binding may precede the first activation)."""
    rows = session.exec(
        select(Definition)
        .where(Definition.company_id == company_id, Definition.name == name)
        .order_by(Definition.version.desc())  # type: ignore[attr-defined]
    ).all()
    row = next((r for r in rows if r.status == ACTIVE), None) or next(
        (r for r in rows if r.status == "draft"), None
    )
    if row is None:
        raise BindingRefused(
            404, "workflow_not_found", f"{name} has no active or draft version"
        )
    if row.lifecycle != LIFECYCLE_OF[point]:
        raise BindingRefused(
            409,
            "lifecycle_mismatch",
            f"the {point} point takes a {LIFECYCLE_OF[point]} workflow; "
            f"{name} is a {row.lifecycle} workflow",
        )
    return row


def bind(
    session: Session,
    company_id: int,
    *,
    workflow_name: str,
    column_id: int | None,
    kind: str | None,
    point: str = TODO,
    by: str,
    user_id: int | None,
) -> WorkflowBinding:
    """Bind *workflow_name* to a ``todo`` column or the ``done`` point, for
    *kind* or any kind, or to the sprint's close."""
    if point not in LIFECYCLE_OF:
        raise BindingRefused(
            422, "point_invalid", "a binding point is todo, done or sprint_close"
        )
    if kind is not None and not workflow_validation.KIND.match(kind):
        raise BindingRefused(422, "kind_invalid", "a task kind or null")
    if kind is not None and point == SPRINT_CLOSE:
        raise BindingRefused(
            422, "kind_invalid", "the sprint's close is bound for no task kind"
        )
    _column(session, company_id, column_id, point)
    row = _workflow(session, company_id, workflow_name, point)
    if not kind_fits(kind, _kind_of(row)):
        raise BindingRefused(
            409,
            "binding_kind_mismatch",
            f"{row.name} applies to {_kind_of(row) or 'any kind'}; "
            f"this binding is for {kind or 'any kind'}"
            + (
                " (QA's test-writing kind binds only a workflow for that kind)"
                if kind == workflows.ACCEPTANCE_TESTS_KIND
                else ""
            ),
        )
    slot = slot_of(point, column_id, kind)
    if session.exec(
        select(WorkflowBinding).where(
            WorkflowBinding.company_id == company_id, WorkflowBinding.slot == slot
        )
    ).first():
        raise BindingRefused(
            409, "binding_taken", "this column and kind are bound: unbind first"
        )
    binding = WorkflowBinding(
        company_id=company_id,
        point=point,
        board_column_id=column_id,
        kind=kind,
        workflow_name=workflow_name,
        slot=slot,
        created_by=by,
        created_by_user_id=user_id,
    )
    session.add(binding)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise BindingRefused(
            409, "binding_taken", "this column and kind were bound at once"
        ) from exc
    _audit(session, binding, by, "workflow_bound")
    session.commit()
    session.refresh(binding)
    return binding


def unbind(session: Session, binding: WorkflowBinding, *, by: str) -> None:
    """Remove *binding*. When it was the last of its name, the name's active
    version applies by kind again (slice 3's rule), unless another unbound
    version already does for that kind."""
    name, company_id = binding.workflow_name, binding.company_id
    others = [b for b in of_name(session, company_id, name) if b.id != binding.id]
    active = active_of(session, company_id, name)
    if not others and active is not None and active.lifecycle == workflows.WORK:
        clash = next(
            (
                r
                for r in unbound_active(session, company_id, also_bound=name)
                if _kind_of(r) == _kind_of(active)
            ),
            None,
        )
        if clash is not None:
            raise BindingRefused(
                409,
                "kind_taken",
                f"unbound, {name} would apply to every task of its kind, as "
                f"{clash.name} v{clash.version} already does: deactivate or "
                "bind one of them first",
            )
    _audit(session, binding, by, "workflow_unbound")
    session.delete(binding)
    session.commit()


def serialize(session: Session, binding: WorkflowBinding) -> dict[str, Any]:
    active = active_of(session, binding.company_id, binding.workflow_name)
    column = (
        session.get(BoardColumn, binding.board_column_id)
        if binding.board_column_id is not None
        else None
    )
    return {
        "id": binding.id,
        "company_id": binding.company_id,
        "point": binding.point,
        "board_column_id": binding.board_column_id,
        "column_label": column.label if column is not None else None,
        "kind": binding.kind,
        "workflow_name": binding.workflow_name,
        "in_force": active is not None,
        "active_version": active.version if active is not None else None,
        "created_by": binding.created_by,
        "created_at": binding.created_at.isoformat() if binding.created_at else None,
    }
