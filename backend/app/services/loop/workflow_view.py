"""A task's workflow as the loop runs it today, read-only (``docs/WORKFLOWS.md``,
slice 1; issue #829).

``task_workflow`` (``GET /v1/tasks/{id}/workflow``, Viewer) answers which
definition applies to a task and where the task stands in it:

- **Resolution.** The definition the task runs: the version pinned on its
  run (``workflow_engine``, slice 3), with whether its sha256 and this
  engine still vouch for it; for a task not started yet, the active version
  that will be pinned; else the built-in for its kind, or the built-in
  default (``contracts/workflows.builtin_for``), with the deployment's
  delivery tests deciding whether ``run_tests`` is in it. The answer carries
  the definition, its sha256 computed here and the validator's reading.
- **Limits.** A built-in carries none: the budgets the loop applies today are
  read from the same functions it calls (``qa_review.rework_limit``, one
  budget per task across causes since issue #766, and
  ``review.MAX_QA_REVIEW_FAILURES``), with what the task has used.
- **Steps.** The task's latest attempt (its events from the last ``claimed``
  on) projected onto each step: a state, the events it rests on, the run and
  the Verification they name. The events are the record; nothing here
  writes one.
- **The terminal guard.** ``contracts/workflows.terminal_guard`` on the
  latest Verification (``record._latest_task_verification``, what the
  delivery gate reads), QA's verdict and the reasons a person must accept
  from ``worker/review_hold.person_hold``, the function the review stage
  calls, so the guard shown never drifts from the hold applied.

The worker does not read this module; it reads the same pin
(``workflow_engine.running``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

from config import settings
from logging_config import setup_logger
from models import BacklogItem, Sprint
from models.agent_run import Verification
from sqlmodel import Session, select

from services.contracts import workflow_plan, workflow_validation, workflows
from services.loop import workflow_bindings, workflow_engine, workflow_release
from services.loop.worker import qa_review, record, review, review_hold, review_steps
from services.platform import company_limits_setting
from services.tasks import task_events, task_projection
from services.tasks.board import DELIVERY_GATE_AUTHOR, QUALITY_GATE_AUTHOR

logger = setup_logger("fabrique-workflow-view")

# A step's state in the task's latest attempt.
PENDING = "pending"  # not reached
RUNNING = "running"  # in flight, or waiting for its turn in the cycle
DONE = "done"
SENT_BACK = "sent_back"  # decided rework: the next attempt starts at produce
BLOCKED = "blocked"
WAITING = "waiting"  # a person decides
NOT_NEEDED = "not_needed"  # the guard asked no person
NOT_PROJECTED = "not_projected"  # no built-in step of this type yet
_NOT_ROLES = (task_events.SYSTEM, task_events.GATE, task_events.PERSON)
REVIEW_EXHAUSTED = "review retries exhausted"


def _author(event: Mapping[str, Any]) -> str:
    return str((event.get("payload") or {}).get("author") or "")


def _text(event: Mapping[str, Any]) -> str | None:
    return (event.get("payload") or {}).get("text")


def _by_role(event: Mapping[str, Any]) -> bool:
    return event.get("actor") not in _NOT_ROLES


def _gate(event: Mapping[str, Any], author: str) -> bool:
    return event.get("actor") == task_events.GATE and _author(event) == author


def latest_attempt(events: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The events from the task's last claim on: its latest attempt."""
    starts = [i for i, e in enumerate(events) if e.get("kind") == "claimed"]
    return list(events[starts[-1] :]) if starts else []


def _verdict(event: Mapping[str, Any], verifications: Mapping[int, Any]) -> str | None:
    row = verifications.get(event.get("verification_id") or -1)
    if row is not None:
        return row["verdict"]
    return ((event.get("payload") or {}).get("verification") or {}).get("verdict")


def _tests_check(event: Mapping[str, Any], verifications: Mapping[int, Any]) -> Any:
    row = verifications.get(event.get("verification_id") or -1) or {}
    for check in row.get("checks") or []:
        if isinstance(check, Mapping) and check.get("name") == "tests_run":
            return {
                "outcome": check.get("outcome") or check.get("status"),
                "observation": check.get("observation"),
            }
    return None


def _step(state: str, events: list[Mapping[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "state": state,
        "event_ids": [e.get("id") for e in events],
        "run_ids": list(dict.fromkeys(e["run_id"] for e in events if e.get("run_id"))),
        "verification_ids": list(
            dict.fromkeys(
                e["verification_id"] for e in events if e.get("verification_id")
            )
        ),
        **extra,
    }


def _produce(attempt: list, status: str) -> dict[str, Any]:
    mine = [
        e
        for e in attempt
        if e.get("kind") in ("claimed", "advised", "delivered")
        or _gate(e, QUALITY_GATE_AUTHOR)
    ]
    delivered = [e for e in attempt if e.get("kind") in ("delivered", "verified")]
    text_gate = [e for e in mine if _gate(e, QUALITY_GATE_AUTHOR)]
    if delivered:
        runs = [e for e in attempt if e.get("kind") == "verified"]
        return _step(DONE, mine + runs[-1:])
    if text_gate:
        last = text_gate[-1]
        state = SENT_BACK if last.get("task_status") == "todo" else BLOCKED
        return _step(state, mine, detail=_text(last))
    if not attempt or status == "todo":
        return _step(PENDING, mine)
    return _step(BLOCKED if status == "blocked" else RUNNING, mine)


def _run_tests(attempt: list, verifications: Mapping[int, Any]) -> dict[str, Any]:
    runs = [e for e in attempt if e.get("kind") == "verified"]
    if not runs:
        return _step(PENDING, [])
    return _step(DONE, runs[-1:], tests=_tests_check(runs[-1], verifications))


def _verify(attempt: list, verifications: Mapping[int, Any]) -> dict[str, Any]:
    runs = [e for e in attempt if e.get("kind") == "verified"]
    gate = [e for e in attempt if _gate(e, DELIVERY_GATE_AUTHOR)]
    if gate:
        last = gate[-1]
        state = SENT_BACK if last.get("task_status") == "todo" else BLOCKED
        verdict = _verdict(runs[-1], verifications) if runs else None
        return _step(state, runs[-1:] + gate, verdict=verdict, detail=_text(last))
    if runs:
        return _step(DONE, runs[-1:], verdict=_verdict(runs[-1], verifications))
    return _step(PENDING, [])


def _review(
    attempt: list, status: str, reviewer: str, own: bool = False, turn: bool = True
) -> dict[str, Any]:
    """A review step: with several (slice 5), only *reviewer*'s verdicts are
    its own (*own*), and it runs only once the reviews before it approved
    (*turn*)."""
    verdicts = [
        e
        for e in attempt
        if e.get("kind") == "reviewed"
        and _by_role(e)
        and (not own or e.get("actor") == reviewer)
    ]
    failed = [e for e in attempt if e.get("kind") == "review_failed"]
    exhausted = [
        e
        for e in attempt
        if e.get("kind") == "blocked"
        and (e.get("payload") or {}).get("reason") == REVIEW_EXHAUSTED
    ]
    mine = verdicts + failed + exhausted
    if verdicts:
        last = verdicts[-1]
        verdict = (last.get("payload") or {}).get("verdict")
        state = (
            DONE
            if verdict == "approved"
            else (BLOCKED if status == "blocked" else SENT_BACK)
        )
        return _step(state, mine, verdict=verdict, reviewer=last.get("actor"))
    if exhausted:
        return _step(BLOCKED, mine, reviewer=reviewer, failures=len(failed))
    state = RUNNING if status == "in_review" and turn else PENDING
    return _step(state, mine, reviewer=reviewer, failures=len(failed))


def _approve(attempt: list, status: str) -> dict[str, Any]:
    holds = [e for e in attempt if e.get("kind") == "risk_hold"]
    closing = [e for e in attempt if e.get("task_status") == "done"]
    if holds:
        if status == "done":
            return _step(
                DONE, holds + closing[-1:], by=(closing or [{}])[-1].get("actor")
            )
        state = WAITING if status == "blocked" else SENT_BACK
        return _step(state, holds, detail=_text(holds[-1]))
    if status == "done":
        return _step(NOT_NEEDED, [])
    return _step(PENDING, [])


def project_steps(
    definition: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    verifications: Mapping[int, Any],
    status: str,
    reviewer: str,
    reviewers: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Each step of *definition* with its state in the latest attempt, in the
    order the steps become ready (``ready_set`` is the set's index).
    *reviewers* names each review step's role when there are several."""
    attempt = latest_attempt(events)
    steps = {s["key"]: s for s in workflows.steps_of(definition)}
    sets, _ = workflows.ready_sets(list(steps.values()))
    out: list[dict[str, Any]] = []
    for index, keys in enumerate(sets):
        for key in keys:
            step = steps[key]
            kind = step["type"]
            if kind == "produce":
                state = _produce(attempt, status)
            elif kind == "run_tests":
                state = _run_tests(attempt, verifications)
            elif kind == "verify":
                state = _verify(attempt, verifications)
            elif kind == "review" and reviewers:
                # Reviews side by side share a ready set and run together
                # (slice 7); each waits only for the reviews before its set.
                turn = all(
                    o["state"] == DONE
                    for o in out
                    if o["type"] == "review" and o["ready_set"] < index
                )
                state = _review(attempt, status, reviewers[key], True, turn)
            elif kind == "review":
                state = _review(attempt, status, reviewer)
            elif kind == "approve":
                state = _approve(attempt, status)
            elif kind == "notify":
                state = _notify(attempt, key)
            else:
                state = _step(NOT_PROJECTED, [])
            out.append({**step, "ready_set": index, **_type_facts(kind), **state})
    return out


def _notify(attempt: list, key: str) -> dict[str, Any]:
    """A notify step is done once the engine recorded it in this attempt; its
    delivery is the outbox's and never the task's (slice 5)."""
    mine = [
        e
        for e in attempt
        if e.get("kind") == "notified" and (e.get("payload") or {}).get("step") == key
    ]
    return _step(DONE if mine else PENDING, mine[-1:])


def _type_facts(kind: str) -> dict[str, Any]:
    """What the step's type does, fixed in code (``contracts/workflows``)."""
    t = workflows.STEP_TYPES[kind]
    return {
        "actor": t.actor,
        "produces": [{"item": i, "nature": n} for i, n in t.produces],
        "may_decide": t.may_decide,
        "locked": kind in workflows.LOCKED,
    }


def effective_limits(
    session: Session, company_id: int, task_id: int | None = None
) -> dict[str, Any]:
    """The budgets the loop applies to the task: its pinned workflow's, else
    the company's settings (the functions the worker calls)."""
    own = company_limits_setting.stored(session, company_id).get("max_reworks")
    pinned = workflow_engine.limits_of(session, task_id)
    source = "company" if own is not None else "deployment"
    return {
        "rework": qa_review.rework_limit(session, company_id, task_id),
        "rework_source": "workflow" if "rework" in pinned else source,
        "rework_counting": workflow_engine.rework_counting(session, task_id),
        "review_failures": workflow_engine.budget(
            session, task_id, "review_failures", review.MAX_QA_REVIEW_FAILURES
        ),
        "review_failures_source": "workflow"
        if "review_failures" in pinned
        else "default",
        "ceiling": workflows.BUDGET_CEILING,
    }


def _verifications(session: Session, company_id: int, events: list) -> dict[int, Any]:
    ids = {e["verification_id"] for e in events if e.get("verification_id")}
    if not ids:
        return {}
    rows = session.exec(
        select(Verification).where(
            Verification.id.in_(ids),  # type: ignore[union-attr]
            Verification.company_id == company_id,
        )
    ).all()
    return {r.id: {"verdict": r.verdict, "checks": r.checks} for r in rows}


async def _guard(
    session: Session,
    item: BacklogItem,
    sprint: Sprint,
    events: list,
    has_review: bool,
    deliverable: str,
    reviews: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """The terminal guard's reading of the task now; with several *reviews*
    (their projected steps) the work is approved only once every one is."""
    status = item.status or "todo"
    attempt = latest_attempt(events)
    closing = [e for e in events if e.get("task_status") == "done"]
    if status == "done":
        last = closing[-1] if closing else {}
        return {
            "state": "closed",
            "closed_by": {
                "event_id": last.get("id"),
                "actor": last.get("actor"),
                "kind": last.get("kind"),
            },
        }
    if status == "discarded":
        return {"state": "discarded"}
    holds = [e for e in attempt if e.get("kind") == "risk_hold"]
    if holds and status == "blocked":
        return {
            "state": "needs_person",
            "decision": workflows.GUARD_PERSON,
            "reasons": [workflows.PERSON_MUST_ACCEPT],
            "hold_reasons": [_text(holds[-1])] if _text(holds[-1]) else [],
            "hold_source": "recorded",
        }
    delivered = any(e.get("kind") == "delivered" for e in attempt)
    if status in ("todo", "in_progress") or not delivered:
        # The attempt's steps before the guard have not handed over yet.
        return {"state": "waiting", "reasons": ["steps_pending"]}
    latest = await asyncio.to_thread(
        record._latest_task_verification, sprint.company_id, item.id
    )
    verdict = latest.verdict if latest is not None else None
    verdicts = [e for e in attempt if e.get("kind") == "reviewed" and _by_role(e)]
    review_verdict = (
        (verdicts[-1].get("payload") or {}).get("verdict") if verdicts else None
    )
    if len(reviews) > 1:
        states = [r.get("state") for r in reviews]
        review_verdict = (
            "approved"
            if all(s == DONE for s in states)
            else ("needs_work" if SENT_BACK in states or BLOCKED in states else None)
        )
    hold_reasons: list[str] = []
    hold_source = "not_read"
    if verdict == "verified" and review_verdict != "needs_work":
        try:
            held, check = await review_hold.person_hold(
                session, item, sprint, deliverable, False
            )
            hold_reasons = list((check or {}).get("reasons") or []) if held else []
            hold_source = "hold_check"
        except Exception as exc:  # noqa: BLE001 - unknown is not absent (rule 7)
            logger.warning("Hold check unreadable for task=%s: %s", item.id, exc)
            hold_source = "unavailable"
    decision = workflows.terminal_guard(
        verdict=verdict,
        has_review=has_review,
        review_verdict=review_verdict,
        hold_reasons=hold_reasons,
    )
    state = {
        workflows.GUARD_CLOSE: "closing",
        workflows.GUARD_PERSON: "needs_person",
        workflows.GUARD_WAIT: "waiting",
        workflows.GUARD_REFUSE: "refused",
    }[decision["decision"]]
    return {
        "state": state,
        **decision,
        "verdict": verdict,
        "verification_id": latest.id if latest is not None else None,
        "hold_reasons": hold_reasons,
        "hold_source": hold_source,
    }


async def task_workflow(
    session: Session, item: BacklogItem, sprint: Sprint
) -> dict[str, Any]:
    """The workflow that applies to *item* and where the task stands in it."""
    delivery_tests = bool(settings.DELIVERY_TESTS_ENABLED)
    resolved = _resolved(session, item, sprint.company_id)
    definition = resolved["definition"] or workflows.builtin_for(
        workflows.WORK, item.kind, delivery_tests=delivery_tests
    )
    validation = workflow_validation.validate(definition, delivery_tests=delivery_tests)
    rows = task_events.for_task(session, item.id)
    events = [task_events.as_dict(e) for e in rows if e.company_id == sprint.company_id]
    task_record = task_projection.TaskRecord(item.comments, events, item.assignee)
    status = item.status or "todo"
    steps = project_steps(
        definition,
        events,
        _verifications(session, sprint.company_id, events),
        status,
        review._reviewer_role(session, sprint, item),
        _reviewers(session, item, sprint, definition),
    )
    reviews = [s for s in steps if s["type"] == "review"]
    guard = await _guard(
        session, item, sprint, events, bool(reviews), task_record.deliverable(), reviews
    )
    has_review = bool(reviews)
    kind_builtin = item.kind == workflows.ACCEPTANCE_TESTS_KIND
    builtin = "builtin_kind" if kind_builtin else "builtin_default"
    return {
        "task_id": item.id,
        "status": status,
        "source": "stored" if resolved["definition"] else "builtin",
        "resolved_from": resolved["from"] or builtin,
        "binding": resolved["binding"]
        or {"point": "todo", "column": None, "kind": item.kind, "id": None},
        "definition": definition,
        "definition_sha256": workflows.definition_sha256(definition),
        "validation": {k: validation[k] for k in ("valid", "refusals", "notes")},
        "delivery_tests": delivery_tests,
        "pinned": resolved["pinned"],
        "record_source": task_record.source,
        "attempt": {
            "number": sum(1 for e in events if e.get("kind") == "claimed"),
            "open": status in ("in_progress", "in_review"),
        },
        "limits": effective_limits(session, sprint.company_id, item.id),
        "used": {
            "reworks": task_record.reworks(),
            "review_failures": task_record.review_failures(),
            "reworks_by_source": _by_source(session, item, task_record, events),
        },
        "has_review": has_review,
        "steps": steps,
        "guard": guard,
        # What a close runs after done, and its runs (slice 8).
        "after_done": workflow_release.task_after_done(
            session, item, sprint.company_id
        ),
    }


def _by_source(
    session: Session, item: BacklogItem, task_record: Any, events: list
) -> dict[str, int] | None:
    """Under ``rework_counting: "per_source"``, each source's spent rework
    (the text gate, the delivery gate, each reviewer by name), as the worker
    counts it (``workflow_engine.reworks``); else ``None``."""
    if workflow_engine.rework_counting(session, item.id) != workflow_plan.PER_SOURCE:
        return None
    reviewers = {
        _author(e) for e in events if e.get("kind") == "reviewed" and _by_role(e)
    }
    sources = [QUALITY_GATE_AUTHOR, DELIVERY_GATE_AUTHOR, *sorted(reviewers - {""})]
    return {
        source: workflow_engine.reworks(session, item.id, task_record, source)
        for source in sources
    }


def _reviewers(
    session: Session, item: BacklogItem, sprint: Sprint, definition: Mapping
) -> dict[str, str] | None:
    """Each review step's role when the definition has several (slice 5), as
    the review stage resolves it (``review_steps.roles``); else ``None``."""
    reviews = workflow_plan.plan(definition)["reviews"]
    if len(reviews) < 2:
        return None
    architect = review_steps.hired(session, sprint.company_id, review_steps.SUBSTITUTE)
    who = review_steps.roles(reviews, item.assignee, architect)
    return {step["key"]: role for step, role in zip(reviews, who, strict=True)}


def _resolved(session: Session, item: BacklogItem, company_id: int) -> dict[str, Any]:
    """The stored definition the task runs (its pin, checked as the worker
    checks it) or will run once started; nothing for a built-in."""
    pin = workflow_engine.current_pin(session, item.id)
    none = {"definition": None, "from": None, "pinned": None, "binding": None}
    if pin is not None:
        try:
            workflow_engine.check(session, pin)
            check: dict[str, Any] = {"runs": True}
        except workflow_engine.CannotRun as error:
            check = {"runs": False, "reason": error.reason, "detail": error.detail}
        return {
            "binding": _binding(session, pin.binding_id, item.kind),
            "definition": pin.graph,
            "from": "pinned",
            "pinned": {
                **workflow_engine.described(pin),
                "state": pin.state,
                "started_at": pin.started_at.isoformat(),
                "check": check,
            },
        }
    if (item.status or "todo") != "todo":
        return none
    binding, rows = workflow_engine.resolve(
        session, company_id, workflow_bindings.column_of_card(item), item.kind
    )
    if len(rows) == 1 and workflow_engine.current_run_start(session, item.id) is None:
        return {
            "definition": rows[0].graph,
            "from": "bound" if binding is not None else "active",
            "pinned": None,
            "binding": _binding(session, getattr(binding, "id", None), item.kind),
        }
    return none


def _binding(session: Session, binding_id: int | None, kind: str | None) -> dict:
    """The binding point a definition was resolved from, for the reader."""
    row = workflow_bindings.by_id(session, binding_id) if binding_id else None
    if row is None:
        return {"point": "todo", "column": None, "kind": kind, "id": None}
    return {
        "point": row.point,
        "column": workflow_bindings.serialize(session, row)["column_label"],
        "kind": row.kind,
        "id": row.id,
    }
