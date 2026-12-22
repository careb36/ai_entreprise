"""The workflow a task runs: resolved, pinned when the task starts and checked
before every use (``docs/WORKFLOWS.md`` §3.5, §4 and §7.3, slice 3; issue
#829).

- **Resolution** (``resolve``, slice 5). Most specific first: the binding
  for the column the task was claimed from and its kind, then that column
  for any kind (``workflow_bindings.resolve``); then ``active_for``, slice
  3's rule over the active work definitions no binding names: one for
  ``acceptance_tests`` replaces QA's test-writing built-in, one with no kind
  replaces the default for every other kind. Nothing bound and nothing
  active: the built-in runs and this module writes nothing, so the loop is
  today's, byte for byte. Two unbound active definitions for one kind
  (activation refuses it; two at once could slip through) block the task
  for a person instead of picking one.
- **Pinning** (``start``, called once the worker claimed the task). The
  definition's id, name, version, graph and the sha256 the backend computed
  are pinned on a ``TaskWorkflowRun`` with the binding it resolved from, for
  tasks started after the version was activated and the binding made: a
  task's start is its first ``claimed`` event since it was
  last done or discarded, so a task already under way keeps what it started
  with, including a re-attempt after a send-back or a person's hold, until
  it settles (§3.5, §9 decision 6).
- **Checking before use** (``check``). Every use reads the pinned graph again
  and recomputes its sha256 against the pin and against the stored version,
  and asks ``contracts/workflow_plan`` whether this engine runs it. Any
  mismatch blocks the task for a person (``refuse``): no step runs on a
  definition the backend cannot vouch for (POSITIONING.md, rule 6; fail
  closed, OWASP ASVS 4.0.3 V1.4).
- **The terminal guard** (``guard_reason``). Under a pinned definition a task
  closes ``done`` only on a ``verified`` Verification (I1, I10): an approval
  of anything else waits for a person, with the guard's reason beside the
  other holds (``worker/review_hold.person_hold``). A built-in keeps
  today's rule, which lets an approval close an unverifiable delivery the
  delivery gate passed.

- **The approve step** (``approve_of``, slice 5). Its ``when: always`` makes
  every delivery wait for acceptance (``approve_always_reason``, read by
  ``worker/review_hold``); its ``approver`` (``approvers``) is
  ``person_only`` or the Manager policy's accept rules it names, read by the
  Manager agent's inbox through ``sprint_control.workflow_approvers``, so
  only the intersection with the company's policy accepts (I9). A pin whose
  graph no longer hashes to its sha256 answers ``person_only`` and
  ``always``: unknown is never wider.

- **Budgets** (``limits_of``, slice 5). A pinned definition's ``limits``
  replace the company's rework budget and the unusable-review budget for
  the task, each within the ceiling of 5 the validator holds (I7); a
  built-in keeps the company's settings, as today. ``reworks`` is what a
  source has spent of it: every cause's send-backs in one shared budget, as
  today, or, under ``rework_counting: "per_source"``, only that source's
  (the text gate, the delivery gate, each reviewer by name), as before
  issue #766. Each source then has the whole budget, so a task still
  settles: at most the budget times the number of sources (I7).

The worker's review stage asks ``worker/workflow_stage`` what the pinned
definition decides; this module never moves a task except to block it for a
person. Events stay the record: the pin is what the task runs, not what
happened.

Taken from Aixle Flow (Apache 2.0), read as data only: the version pinned on
each run with a server-computed digest, a new version applying only to runs
started after it, and the database as the authority.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from logging_config import setup_logger
from models import BacklogItem, Sprint, TaskEvent, TaskWorkflowRun, WorkflowDefinition
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from services.contracts import text_codes, workflow_plan, workflows
from services.loop import workflow_bindings
from services.platform.agent_service import AgentService
from services.tasks import board, task_events, task_projection

logger = setup_logger("fabrique-workflow-engine")

RUNNING, DONE, REFUSED = "running", "done", "refused"
# Why a pinned or resolved definition cannot run.
DIGEST_MISMATCH = "digest_mismatch"
ENGINE_UNSUPPORTED = "engine_unsupported"
AMBIGUOUS = "ambiguous"
ENDS = ("done", "discarded")
# The flags of a block only a person lifts: never retried, never reviewed again.
PERSON_FLAGS = {
    "explicit_block": True,
    "needs_person": True,
    "retryable": False,
    "retry": False,
}


class CannotRun(Exception):
    """A definition the engine will not run, with the reason by name."""

    def __init__(self, reason: str, detail: str, **workflow: Any):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.workflow = workflow


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _naive(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def kind_of(graph: Any) -> str | None:
    applies = graph.get("applies_to") if isinstance(graph, dict) else None
    return applies.get("kind") if isinstance(applies, dict) else None


def active_for(
    session: Session, company_id: int, kind: str | None
) -> list[WorkflowDefinition]:
    """The active work definitions no binding names that replace the
    built-in for *kind* (slice 3's rule)."""
    rows = workflow_bindings.unbound_active(session, company_id)
    exact = [r for r in rows if kind and kind_of(r.graph) == kind]
    if exact or kind == workflows.ACCEPTANCE_TESTS_KIND:
        return exact
    return [r for r in rows if kind_of(r.graph) is None]


def resolve(
    session: Session, company_id: int, column_id: int | None, kind: str | None
) -> tuple[Any, list[WorkflowDefinition]]:
    """The binding (or None) and the definitions that apply to a task of
    *kind* claimed from *column_id*, most specific first (§3.5)."""
    bound = workflow_bindings.resolve(session, company_id, column_id, kind)
    if bound is not None:
        return bound[0], [bound[1]]
    return None, active_for(session, company_id, kind)


def current_pin(session: Session, task_id: int | None) -> TaskWorkflowRun | None:
    """The pin of the run the task is in, if a stored definition runs it."""
    if task_id is None:
        return None
    pin = session.exec(
        select(TaskWorkflowRun)
        .where(TaskWorkflowRun.task_id == task_id, TaskWorkflowRun.state == RUNNING)
        .order_by(TaskWorkflowRun.id.desc())  # type: ignore[union-attr]
    ).first()
    if not isinstance(pin, TaskWorkflowRun):
        return None
    ended = session.exec(
        select(TaskEvent.id).where(
            TaskEvent.task_id == task_id,
            TaskEvent.id > (pin.start_event_id or 0),  # type: ignore[operator]
            TaskEvent.task_status.in_(ENDS),  # type: ignore[union-attr]
        )
    ).first()
    return None if ended is not None else pin


def described(pin: TaskWorkflowRun) -> dict[str, Any]:
    """What an event or a reader names of a pin."""
    return {
        "definition_id": pin.definition_id,
        "name": pin.name,
        "version": pin.version,
        "graph_sha256": pin.graph_sha256,
        "run_id": pin.id,
    }


def check(session: Session, pin: TaskWorkflowRun) -> dict[str, Any]:
    """The plan of *pin*, after its digest is recomputed against the pin and
    the stored version; ``CannotRun`` when anything disagrees."""
    who = {"name": pin.name, "version": pin.version}
    computed = workflows.definition_sha256(pin.graph or {})
    row = session.get(WorkflowDefinition, pin.definition_id)
    if (
        computed != pin.graph_sha256
        or row is None
        or row.graph_sha256 != pin.graph_sha256
        or workflows.definition_sha256(row.graph or {}) != row.graph_sha256
    ):
        raise CannotRun(
            DIGEST_MISMATCH,
            "the pinned graph no longer matches the sha256 recorded when the "
            "run started",
            **who,
            graph_sha256=pin.graph_sha256,
            computed_sha256=computed,
        )
    plan = workflow_plan.plan(pin.graph or {})
    if not plan["runs"]:
        raise CannotRun(
            ENGINE_UNSUPPORTED,
            "; ".join(r["detail"] for r in plan["refusals"]),
            **who,
        )
    return plan


def running(session: Session, item: BacklogItem) -> dict[str, Any] | None:
    """The pin and plan the task runs now, checked; ``None`` for a built-in."""
    pin = current_pin(session, item.id)
    if pin is None:
        return None
    return {"pin": pin, "plan": check(session, pin)}


def current_run_start(session: Session, task_id: int) -> TaskEvent | None:
    """The task's first ``claimed`` event since it was last done or discarded."""
    events = session.exec(
        select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.id)  # type: ignore[arg-type]
    ).all()
    start = None
    for event in events:
        if event.task_status in ENDS:
            start = None
        elif event.event_type == "claimed" and start is None:
            start = event
    return start


def start(session: Session, item: BacklogItem, company_id: int) -> dict | None:
    """Pin the definition *item* starts under (flushed, not committed); the
    run it is in when it has one; ``None`` when the built-in runs it."""
    if (run := running(session, item)) is not None:
        return run
    begun = current_run_start(session, item.id)
    column = workflow_bindings.column_of_claim(begun)
    binding, rows = resolve(session, company_id, column, item.kind)
    if not rows:
        return None
    if len(rows) > 1:
        raise CannotRun(
            AMBIGUOUS,
            "more than one active workflow applies to "
            + (f"{item.kind} tasks" if item.kind else "this task")
            + ": "
            + ", ".join(f"{r.name} v{r.version}" for r in rows),
        )
    row = rows[0]
    since = [row.activated_at, getattr(binding, "created_at", None)]
    if begun is None or any(
        at is not None and _naive(begun.created_at) < _naive(at) for at in since
    ):
        # Under way before the version was activated or bound: it keeps the
        # built-in.
        return None
    pin = TaskWorkflowRun(
        company_id=company_id,
        task_id=item.id,
        definition_id=row.id,
        name=row.name,
        version=row.version,
        graph=row.graph,
        graph_sha256=row.graph_sha256,
        start_event_id=begun.id,
        binding_id=getattr(binding, "id", None),
    )
    plan = check(session, pin)
    session.add(pin)
    session.flush()
    return {"pin": pin, "plan": plan}


def limits_of(session: Session, task_id: int | None) -> dict[str, Any]:
    """The budgets the task's pinned definition sets (slice 5), when its graph
    still hashes to the pin; nothing for a built-in, whose budgets are the
    company's. A pin whose digest fails sets nothing here: every stage's
    ``check`` blocks the task for a person first."""
    pin = current_pin(session, task_id)
    if pin is None or workflows.definition_sha256(pin.graph or {}) != pin.graph_sha256:
        return {}
    limits = (pin.graph or {}).get("limits")
    return dict(limits) if isinstance(limits, dict) else {}


def budget(session: Session, task_id: int | None, name: str, default: int) -> int:
    """The pinned definition's budget *name* for the task, else *default*."""
    value = limits_of(session, task_id).get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def rework_counting(session: Session, task_id: int | None) -> str:
    """``per_source`` when the task's pinned definition counts rework per
    source (and its graph still hashes to the pin), else ``shared``."""
    return workflow_plan.rework_counting({"limits": limits_of(session, task_id)})


def reworks(
    session: Session, task_id: int | None, task_record: Any, source: str
) -> int:
    """The send-backs that count against *source*'s rework budget: every
    cause's since a person's send-back (one shared budget, today's), or only
    *source*'s (the comment author of a gate or a reviewer) per source."""
    if rework_counting(session, task_id) == workflow_plan.PER_SOURCE:
        return _spent_by(task_record, source)
    return task_record.reworks()


def _spent_by(task_record: Any, source: str) -> int:
    """*source*'s rework requests since a person's send-back, from the events
    when they cover the thread, else from the thread (as before #766)."""
    if task_record.events is None:
        return board.rework_requests_by(task_record.comments, source)
    return task_projection.rework_requests_by_from_events(task_record.events, source)


class _SourceRecord:
    """A task record whose ``reworks`` is one source's spent budget."""

    def __init__(self, task_record: Any, spent: int):
        self._record, self._spent = task_record, spent

    def reworks(self) -> int:
        return self._spent

    def __getattr__(self, name: str) -> Any:
        return getattr(self._record, name)


def record_for(
    session: Session, task_id: int | None, task_record: Any, source: str
) -> Any:
    """*task_record* as *source*'s budget reads it: itself under one shared
    budget, else a record whose ``reworks`` counts *source*'s send-backs."""
    if rework_counting(session, task_id) != workflow_plan.PER_SOURCE:
        return task_record
    return _SourceRecord(task_record, _spent_by(task_record, source))


def refuse(session: Session, item: BacklogItem, error: CannotRun) -> None:
    """Block *item* for a person because its workflow cannot run; the pin,
    if any, ends ``refused``. Audited; the caller commits."""
    pin = current_pin(session, item.id)
    if pin is not None:
        pin.state, pin.reason, pin.ended_at = REFUSED, error.reason, _now()
        session.add(pin)
    who = error.workflow
    named = f"{who['name']} v{who['version']}" if who.get("name") else "the workflow"
    task_events.record(
        session,
        item,
        "blocked",
        task_events.SYSTEM,
        status="blocked",
        text=text_codes.say(
            "workflow.cannot_run",
            f"Workflow {named} cannot run ({error.reason}): {error.detail}. "
            "Blocked for manual triage.",
            quote=f"{error.reason}: {error.detail}",
            name=named if who.get("name") else "—",
        ),
        payload={"reason": f"workflow {error.reason}", "workflow": who},
        flags=PERSON_FLAGS,
    )
    sprint = session.get(Sprint, item.sprint_id)
    if sprint is not None:
        AgentService().audit_interaction(
            session=session,
            company_id=sprint.company_id,
            interaction_id=f"task:{item.id}:workflow",
            agent_id="system:workflow-engine",
            action="workflow_refused",
            details={"task_id": item.id, "reason": error.reason},
            result={**who, "detail": error.detail},
            decision_signature=None,
            cost_tokens=0,
            commit=False,
        )
    logger.warning(
        "Workflow refused for task=%s: %s (%s)", item.id, error.reason, error.detail
    )


def start_task(engine: Engine, item_id: int) -> bool:
    """At the claim: pin the task's workflow, or block it for a person.
    ``True`` when the task may run (a built-in included)."""
    with Session(engine) as session:
        item = session.get(BacklogItem, item_id)
        sprint = session.get(Sprint, item.sprint_id) if item is not None else None
        if item is None or sprint is None:
            return True
        try:
            start(session, item, sprint.company_id)
        except CannotRun as error:
            session.rollback()
            item = session.get(BacklogItem, item_id)
            refuse(session, item, error)
            session.commit()
            return False
        session.commit()
        return True


def guard_reason(pin: TaskWorkflowRun | None, verification: Any) -> str | None:
    """Why the terminal guard of a pinned definition will not close the task
    on its own (I1, I10): its latest Verification is missing or not
    ``verified``. ``None`` for a built-in, whose rule is today's."""
    if pin is None:
        return None
    verdict = getattr(verification, "verdict", None)
    reading = workflows.terminal_guard(
        verdict=verdict, has_review=False, review_verdict=None, hold_reasons=()
    )
    if reading["decision"] != workflows.GUARD_REFUSE:
        return None
    guard = f"the terminal guard of workflow {pin.name} v{pin.version}"
    if verdict is None:
        return text_codes.say(
            "reason.guard_unrecorded",
            f"{guard}: no Verification of this delivery is recorded",
            name=pin.name,
            version=pin.version,
        )
    return text_codes.say(
        "reason.guard_verdict",
        f"{guard}: its latest Verification is {verdict}, not verified",
        name=pin.name,
        version=pin.version,
        verdict=text_codes.verdict(verdict),
    )


def approve_of(pin: TaskWorkflowRun | None) -> dict[str, Any] | None:
    """The pinned definition's ``approve`` step as the engine reads it
    (``when``, ``approver``); ``None`` for a built-in or a definition without
    one. A graph that no longer hashes to the pin asks a person every time,
    and only a person (fail closed)."""
    if pin is None:
        return None
    if workflows.definition_sha256(pin.graph or {}) != pin.graph_sha256:
        return {"key": None, "when": "always", "approver": workflows.PERSON_ONLY}
    return workflow_plan.plan(pin.graph or {})["approve"]


def approvers(session: Session, task_id: int | None) -> str | list[str] | None:
    """Who the task's pinned ``approve`` step lets accept a held delivery:
    ``person_only``, or the accept rules it names; ``None`` when no pinned
    step narrows the Manager policy (I9)."""
    step = approve_of(current_pin(session, task_id))
    return None if step is None else step["approver"]


def approve_always_reason(pin: TaskWorkflowRun | None) -> str | None:
    """Why the pinned ``approve`` step holds every delivery for acceptance,
    or ``None`` when it asks only when the guard does."""
    step = approve_of(pin)
    if pin is None or step is None or step["when"] != "always":
        return None
    return text_codes.say(
        "reason.approve_always",
        f"the approve step of workflow {pin.name} v{pin.version} asks for "
        "acceptance of every delivery",
        name=pin.name,
        version=pin.version,
    )
