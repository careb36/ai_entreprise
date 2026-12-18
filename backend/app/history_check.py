"""An independent checker of task histories.

It reads what the database holds about each task (status, comment thread,
the task worker's runs, the company's messages, the task's events and its
pinned workflows) and reports histories the loop must never produce, each as
``<rule>: <detail>``:

- ``done_without_approval``, ``approved_without_delivery``,
  ``done_without_verified_delivery`` (closed by an approval while the latest
  run was not ``verified``), ``high_risk_done_without_person`` (a hold closed
  with no person after it; the Manager agent may close a hold of autonomy
  level 1 under its policy, any hold under ``accept_high_risk``),
  ``carried_twice``, ``worked_before_dependency`` (delivered before a task it
  depends on was done: not done, or closed after this task's first
  deliverable), ``decision_without_escalation``, ``discarded_without_person``,
  ``criteria_verified_without_run`` and ``read_without_hash``;
- ``closed_on_evidence_*`` (``docs/WORKFLOWS.md`` I6, slice 3): a close with
  no review is the ``system``'s, to ``done``, after a delivery with no hold
  since, on a ``verified`` latest run, under a pin whose graph hashes to the
  sha256 the event names and has no ``review``;
- ``done_before_every_review`` (slice 5): under a pinned graph of several
  reviews, ``done`` (other than by a person) only after every review approved
  the current delivery. An approval naming its ``workflow_step`` is one
  before the last and never dates a close;
- the events beside the thread (issue #324): ``comment_without_event``,
  ``comment_differs_from_event``, ``event_without_comment``,
  ``comments_out_of_order`` and, once the events render the whole thread,
  ``done_without_approval_event``, ``discarded_without_event`` and
  ``status_differs_from_events``.

It imports none of the production readers and restates the markers and the
definition hash it looks for, so a bug shared with them cannot hide here. It
runs in ``tests/test_history_check.py`` and at the end of
``scripts/e2e/run.sh`` (``PYTHONPATH=.:app python app/history_check.py``),
which prints every violation and exits 1 when there is one.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime
from typing import Any

# Restated on purpose; see the module docstring.
_GATE_AUTHORS = {"quality gate", "verifier"}
_PERSON = "user"
_CARRIED_TO = "Carried over to sprint"
_RISK_HOLD = "High-risk delivery approved by QA, waiting for a person to accept it"
_ANSWERS = "Answers escalation #"
_DECISION_FIRST_LINES = ("Triage decision:",)
_TASK_WORKER = "le-fabrique-task-worker"
_HUMAN_LED = "autonomy level 1: every approved task waits for a person"
_MANAGER_AGENT = "manager agent"
_AGENT_ACCEPTED = "Accepted by the Manager agent"
_OVERRIDE = "Override:"  # a person taking back the Manager agent's decision
_HIGH_RISK_RULE = "(rule accept_high_risk,"  # lets the agent accept any hold
_CLOSED_ON_EVIDENCE = "closed_on_evidence"  # a close with no review (slice 3)
_CLOSED_ON_EVIDENCE_TEXT = "Closed on evidence"


def _author(comment: dict[str, Any]) -> str:
    return str(comment.get("author") or "").strip().lower()


def _text(comment: dict[str, Any]) -> str:
    return str(comment.get("text") or "").strip()


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    return event.get("payload") or {}


def _is_approval(comment: dict[str, Any]) -> bool:
    return _author(comment) not in _GATE_AUTHORS | {"system", _PERSON} and _text(
        comment
    ).upper().startswith("APPROVED:")


def _is_agent_acceptance(comment: dict[str, Any]) -> bool:
    return _author(comment) == _MANAGER_AGENT and _text(comment).startswith(
        _AGENT_ACCEPTED
    )


def _is_deliverable(comment: dict[str, Any]) -> bool:
    text = _text(comment)
    return (
        bool(text)
        and not _is_agent_acceptance(comment)
        and _author(comment) not in _GATE_AUTHORS | {"system", _PERSON}
        and not text.upper().startswith(("APPROVED:", "NEEDS WORK:"))
        and not text.startswith("ARCHITECT_CONSULTED:")
    )


def _answered(body: str) -> int | None:
    for line in (body or "").split("\n"):
        line = line.strip()
        if line.startswith(_ANSWERS) and line[len(_ANSWERS) :].isdigit():
            return int(line[len(_ANSWERS) :])
    return None


def _when(comment: dict[str, Any]) -> datetime | None:
    raw = str(comment.get("created_at") or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return (
        parsed if parsed.tzinfo is None else parsed.astimezone(UTC).replace(tzinfo=None)
    )


def _started_at(comments: list[dict[str, Any]]) -> datetime | None:
    """When the task's first deliverable was posted."""
    return next((_when(c) for c in comments if _is_deliverable(c)), None)


def _is_platform_close(comment: dict[str, Any]) -> bool:
    return _author(comment) == "system" and _text(comment).startswith(
        _CLOSED_ON_EVIDENCE_TEXT
    )


def _is_closing(comment: dict[str, Any]) -> bool:
    return (
        _is_approval(comment)
        or _author(comment) == _PERSON
        or _is_agent_acceptance(comment)
        or _is_platform_close(comment)
    )


def _reopens(comment: dict[str, Any]) -> bool:
    """A comment after which the task is not closed any more: new work, a
    high-risk hold, or a person taking back the Manager agent's decision."""
    return (
        _is_deliverable(comment)
        or (_author(comment) == "system" and _text(comment).startswith(_RISK_HOLD))
        or (_author(comment) == _PERSON and _text(comment).startswith(_OVERRIDE))
    )


def _closed_at(
    comments: list[dict[str, Any]], events: list[dict[str, Any]] | None = None
) -> datetime | None:
    """When the task was closed: the first closing comment after the last
    that reopened it (a later note does not close it again, run 43752094404),
    else the last closing one. An approval whose event names its
    ``workflow_step`` is a review before the last (slice 5): it closes nothing."""
    steps = {e.get("id") for e in events or [] if _payload(e).get("workflow_step")}
    closed: dict[str, Any] | None = None
    last_closing: dict[str, Any] | None = None
    for comment in comments:
        if _reopens(comment):
            closed = None
        elif _is_closing(comment) and comment.get("event_id") not in steps:
            last_closing = comment
            if closed is None:
                closed = comment
    chosen = closed or last_closing
    return _when(chosen) if chosen else None


def check_events(
    comments: list[dict[str, Any]], status: Any, events: list[dict[str, Any]]
) -> list[str]:
    """Where the thread and the events disagree (nothing for a thread from
    before events): every comment naming an event renders it, and every event
    with ``text`` keeps its comment, in order, so one deleted or moved shows."""
    if not events and not any("event_id" in c for c in comments):
        return []
    violations: list[str] = []
    by_id = {e.get("id"): e for e in events}
    for index, comment in enumerate(comments):
        if "event_id" not in comment:
            continue
        event = by_id.get(comment.get("event_id"))
        if event is None:
            violations.append(
                f"comment_without_event: comment {index} names event "
                f"{comment.get('event_id')}, which the task does not have"
            )
            continue
        payload = event.get("payload") or {}
        said = (_author(comment), _text(comment))
        rendered = (
            str(payload.get("author") or "").strip().lower(),
            str(payload.get("text") or "").strip(),
        )
        if said != rendered:
            violations.append(
                f"comment_differs_from_event: comment {index} and event "
                f"{event.get('id')} ({event.get('kind')}) say different things"
            )
    rendering = [e.get("id") for e in events if "text" in (e.get("payload") or {})]
    named = [c.get("event_id") for c in comments if c.get("event_id") in by_id]
    kept = set(named)
    for event_id in rendering:
        if event_id not in kept:
            event = by_id[event_id]
            violations.append(
                f"event_without_comment: event {event_id} ({event.get('kind')}) "
                "renders a comment the thread no longer has"
            )
    shown = set(rendering)
    if [i for i in named if i in shown] != [i for i in rendering if i in kept]:
        violations.append(
            "comments_out_of_order: the thread's comments are not in the order "
            "of the events they render"
        )
    whole = (
        bool(comments)
        and all(c.get("event_id") in by_id for c in comments)
        and not any(e.get("kind") == "legacy" for e in events)
    )
    if not whole:
        return violations
    if status == "done" and not any(
        e.get("kind") in ("approved_by_person", _CLOSED_ON_EVIDENCE)
        or (
            e.get("kind") == "reviewed"
            and (e.get("payload") or {}).get("verdict") == "approved"
        )
        for e in events
    ):
        violations.append("done_without_approval_event")
    if status == "discarded" and not any(
        e.get("kind") == "discarded"
        and (e.get("payload") or {}).get("author") == _PERSON
        and str((e.get("payload") or {}).get("text") or "").strip()
        for e in events
    ):
        violations.append("discarded_without_event")
    left = next(
        (e.get("task_status") for e in reversed(events) if e.get("task_status")),
        "todo",
    )
    if status and left != status:
        violations.append(
            f"status_differs_from_events: the task is {status}, its events left it {left}"
        )
    return violations


def check_task(
    task: dict[str, Any],
    runs: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    others: dict[int, Any] | None = None,
    events: list[dict[str, Any]] | None = None,
    pins: list[dict[str, Any]] | None = None,
) -> list[str]:
    """The violations in one task's history, as ``"<rule>: <detail>"`` lines.

    *task* has ``id``, ``status``, ``comments``, ``depends_on``; *runs* are
    the task worker's runs with ``version``, ``status``, ``verified_criteria``,
    ``observed_test_run`` and ``reads_without_hash`` (``_run_facts``);
    *messages* have ``id``, ``kind``, ``body``; *others* maps the tasks it
    depends on to their ``status``, ``comments`` and ``events`` (a bare status
    is accepted); *events* are its events in order (``id``, ``kind``,
    ``actor``, ``task_status``, ``payload``); *pins* its pinned workflow runs
    (``graph``, ``graph_sha256``, ``start_event_id``), oldest first.
    """
    comments = [c for c in task.get("comments") or [] if isinstance(c, dict)]
    status = task.get("status")
    violations: list[str] = []

    violations.extend(check_events(comments, status, events or []))
    approvals = [i for i, c in enumerate(comments) if _is_approval(c)]
    person_notes = [i for i, c in enumerate(comments) if _author(c) == _PERSON]

    for index in approvals:
        if not any(_is_deliverable(c) for c in comments[:index]):
            violations.append(f"approved_without_delivery: comment {index}")

    if status == "discarded" and not person_notes:
        violations.append("discarded_without_person")

    closes = [e for e in events or [] if e.get("kind") == _CLOSED_ON_EVIDENCE]
    violations.extend(_closed_on_evidence(closes, events or [], runs, pins or []))
    violations.extend(_every_review(events or [], pins or []))
    if status == "done":
        platform_closed = any(_is_platform_close(c) for c in comments) and closes
        if not approvals and not person_notes and not platform_closed:
            violations.append("done_without_approval")
        closed_by_person = bool(person_notes) and (
            not approvals or person_notes[-1] > approvals[-1]
        )
        if approvals and not closed_by_person:
            latest = max(runs, key=lambda r: r.get("version") or 0) if runs else None
            if latest is None:
                violations.append("done_without_verified_delivery: no run recorded")
            elif latest.get("status") != "verified":
                violations.append(
                    "done_without_verified_delivery: latest run "
                    f"v{latest.get('version')} is {latest.get('status')}"
                )
        holds = [
            i
            for i, c in enumerate(comments)
            if _author(c) == "system" and _text(c).startswith(_RISK_HOLD)
        ]
        agent_accepts = [i for i, c in enumerate(comments) if _is_agent_acceptance(c)]
        strict = [i for i in agent_accepts if _HIGH_RISK_RULE in _text(comments[i])]
        human_led = bool(holds) and _HUMAN_LED in _text(comments[holds[-1]])
        if (
            holds
            and not any(i > holds[-1] for i in person_notes)
            and not (human_led and any(i > holds[-1] for i in agent_accepts))
            and not any(i > holds[-1] for i in strict)
        ):
            violations.append("high_risk_done_without_person")

    started = _started_at(comments)
    worked = started is not None or status in ("done", "in_progress", "in_review")
    for dep in task.get("depends_on") or [] if worked else []:
        other = (others or {}).get(dep)
        if isinstance(other, str):
            other = {"status": other, "comments": []}
        dep_status = (other or {}).get("status", "missing")
        if dep_status != "done":
            violations.append(
                f"worked_before_dependency: task {dep} is {dep_status}, not done"
            )
            continue
        closed = _closed_at(
            [c for c in (other or {}).get("comments") or [] if isinstance(c, dict)],
            (other or {}).get("events"),
        )
        if started is not None and closed is not None and started < closed:
            violations.append(
                f"worked_before_dependency: task {dep} got done at "
                f"{closed.isoformat()}, after this task delivered at {started.isoformat()}"
            )

    for run in runs:
        if run.get("verified_criteria") and not run.get("observed_test_run"):
            violations.append(
                f"criteria_verified_without_run: run v{run.get('version')} marks "
                f"{', '.join(str(c) for c in run['verified_criteria'])} as passed with no test run observed"
            )
        # A file the Developer read is evidence only with the hash the daemon
        # reported; a read without one is a claim dressed as an observation.
        if run.get("reads_without_hash"):
            violations.append(
                f"read_without_hash: run v{run.get('version')} records a read of "
                f"{', '.join(str(p) for p in run['reads_without_hash'])} with no sha256"
            )

    carried = sum(1 for c in comments if _text(c).startswith(_CARRIED_TO))
    if carried > 1:
        violations.append(f"carried_twice: carried {carried} times")

    escalations = {m.get("id") for m in messages if m.get("kind") == "escalation"}
    for message in messages:
        if message.get("kind") != "decision":
            continue
        body = str(message.get("body") or "")
        if not body.startswith(_DECISION_FIRST_LINES):
            continue
        answers = _answered(body)
        if answers is not None and answers not in escalations:
            violations.append(
                f"decision_without_escalation: message {message.get('id')} "
                f"answers #{answers}, which this task never had"
            )
        elif answers is None and not escalations:
            violations.append(
                f"decision_without_escalation: message {message.get('id')} "
                "on a task never escalated"
            )
    return violations


def _sha256(graph: Any) -> str:
    """The digest of a definition: sorted keys, no spaces, UTF-8 (restated)."""
    text = json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _closed_on_evidence(
    closes: list[dict[str, Any]],
    events: list[dict[str, Any]],
    runs: list[dict[str, Any]],
    pins: list[dict[str, Any]],
) -> list[str]:
    """Each platform close holds on its own record, whatever the loop says."""
    found: list[str] = []
    latest = max(runs, key=lambda r: r.get("version") or 0) if runs else None
    for close in closes:
        where = f"event {close.get('id')}"
        payload = close.get("payload") or {}
        if close.get("actor") != "system":
            found.append(f"closed_on_evidence_not_by_system: {where}")
        if close.get("task_status") != "done":
            found.append(f"closed_on_evidence_not_done: {where}")
        before = events[: events.index(close)] if close in events else []
        delivered = [i for i, e in enumerate(before) if e.get("kind") == "delivered"]
        if not delivered:
            found.append(f"closed_on_evidence_without_delivery: {where}")
        elif any(e.get("kind") == "risk_hold" for e in before[delivered[-1] :]):
            found.append(f"closed_on_evidence_over_hold: {where}")
        if latest is None or latest.get("status") != "verified":
            state = "no run" if latest is None else latest.get("status")
            found.append(f"closed_on_evidence_without_verified_run: {where} ({state})")
        named = str((payload.get("workflow") or {}).get("graph_sha256") or "")
        pin = next((p for p in pins if p.get("graph_sha256") == named), None)
        if not named or pin is None:
            found.append(f"closed_on_evidence_without_pin: {where}")
            continue
        graph = pin.get("graph") or {}
        if _sha256(graph) != named:
            found.append(f"closed_on_evidence_digest_mismatch: {where}")
        if any(
            isinstance(step, dict) and step.get("type") == "review"
            for step in graph.get("steps") or []
        ):
            found.append(f"closed_on_evidence_with_review: {where}")
    return found


def _every_review(events: list[dict[str, Any]], pins: list[dict[str, Any]]) -> list:
    """Under a pinned graph of several reviews, a close to ``done`` (other than
    by a person) follows as many distinct reviewers' approvals since the last
    ``delivered`` as the graph has reviews (their roles are distinct)."""
    found, left, delivered = [], "todo", -1
    for index, event in enumerate(events):
        status, at = event.get("task_status"), event.get("id") or 0
        delivered = index if event.get("kind") == "delivered" else delivered
        if status == "done" and left != "done" and event.get("actor") != "person":
            pin = [p for p in pins if (p.get("start_event_id") or 0) <= at][-1:]
            steps = (pin[0].get("graph") or {}).get("steps") or [] if pin else []
            reviews = sum(
                1 for s in steps if isinstance(s, dict) and s.get("type") == "review"
            )
            approved = {
                e.get("actor")
                for e in events[delivered + 1 : index + 1]
                if delivered >= 0
                and e.get("kind") == "reviewed"
                and _payload(e).get("verdict") == "approved"
                and e.get("actor") not in ("system", "gate", "person")
            }
            if reviews > 1 and len(approved) < reviews:
                found.append(
                    f"done_before_every_review: event {at} closes after "
                    f"{len(approved)} of {reviews} reviews approved the delivery"
                )
        left = status or left
    return found


def _run_facts(verification: Any) -> dict[str, Any]:
    """What a verification row says: the criteria its ``criteria_tests`` check
    marked as passed, and whether its evidence holds an observed test run."""
    if verification is None:
        return {
            "verified_criteria": [],
            "observed_test_run": False,
            "reads_without_hash": [],
        }
    passed = [
        str(cid)
        for check in verification.checks or []
        if isinstance(check, dict) and check.get("name") == "criteria_tests"
        for cid, result in (check.get("results") or {}).items()
        if result == "pass"
    ]
    exit_code = ((verification.evidence or {}).get("test_run") or {}).get("exit_code")
    # The daemon reports an integer; one that travelled as text still counts.
    observed = (isinstance(exit_code, int) and not isinstance(exit_code, bool)) or (
        isinstance(exit_code, str) and exit_code.strip().lstrip("-").isdigit()
    )
    reads_without_hash = [
        str(call.get("path") or "?")
        for call in (verification.evidence or {}).get("tool_calls") or []
        if isinstance(call, dict)
        and call.get("server") == "workspace"
        and not call.get("is_error")
        and (
            (call.get("tool") == "read" and not call.get("sha256"))
            # An applied edit carries the file's hash before and after.
            or (
                call.get("tool") == "edit"
                and not (call.get("sha256_before") and call.get("sha256_after"))
            )
        )
    ]
    return {
        "verified_criteria": passed,
        "observed_test_run": observed,
        "reads_without_hash": reads_without_hash,
    }


def check_database() -> list[str]:
    """Every task in the database, checked; violations prefixed with the task id."""
    from database import engine
    from models import (
        AgentMessage,
        AgentRun,
        BacklogItem,
        TaskEvent,
        TaskWorkflowRun,
        Verification,
    )
    from sqlmodel import Session, select

    found: list[str] = []
    with Session(engine) as session:
        runs_by_ref: dict[str, list[dict[str, Any]]] = {}
        for run in session.exec(
            select(AgentRun).where(AgentRun.producer == _TASK_WORKER)
        ).all():
            verification = session.exec(
                select(Verification)
                .where(Verification.agent_run_id == run.id)
                .order_by(Verification.id.desc())
            ).first()
            runs_by_ref.setdefault(run.external_ref, []).append(
                {
                    "version": run.version,
                    "status": run.status,
                    **_run_facts(verification),
                }
            )
        messages_by_task: dict[int, list[dict[str, Any]]] = {}
        for message in session.exec(select(AgentMessage)).all():
            if message.backlog_item_id is not None:
                messages_by_task.setdefault(message.backlog_item_id, []).append(
                    {"id": message.id, "kind": message.kind, "body": message.body}
                )
        events_by_task: dict[int, list[dict[str, Any]]] = {}
        for event in session.exec(
            select(TaskEvent)
            .where(TaskEvent.task_id.is_not(None))  # type: ignore[union-attr]
            .order_by(TaskEvent.task_id, TaskEvent.id)
        ).all():
            events_by_task.setdefault(event.task_id, []).append(
                {
                    "id": event.id,
                    "kind": event.event_type,
                    "actor": event.actor,
                    "task_status": event.task_status,
                    "payload": event.payload or {},
                }
            )
        pins_by_task: dict[int, list[dict[str, Any]]] = {}
        for pin in session.exec(
            select(TaskWorkflowRun).order_by(TaskWorkflowRun.start_event_id)
        ).all():
            pins_by_task.setdefault(pin.task_id, []).append(
                {
                    "graph": pin.graph or {},
                    "graph_sha256": pin.graph_sha256,
                    "start_event_id": pin.start_event_id,
                }
            )
        items = session.exec(select(BacklogItem)).all()
        others = {
            item.id: {
                "status": item.status,
                "comments": item.comments or [],
                "events": events_by_task.get(item.id, []),
            }
            for item in items
        }
        for item in items:
            task = {
                "id": item.id,
                "status": item.status,
                "comments": item.comments,
                "depends_on": item.depends_on
                if isinstance(item.depends_on, list)
                else [],
            }
            for violation in check_task(
                task,
                runs_by_ref.get(f"task-{item.id}", []),
                messages_by_task.get(item.id, []),
                others,
                events_by_task.get(item.id, []),
                pins_by_task.get(item.id, []),
            ):
                found.append(f"task {item.id} ({item.title}): {violation}")
    return found


if __name__ == "__main__":
    problems = check_database()
    for problem in problems:
        print(problem)
    print(f"{len(problems)} illegal history(ies)")
    sys.exit(1 if problems else 0)
