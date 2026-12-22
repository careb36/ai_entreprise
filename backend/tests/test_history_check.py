"""
The independent checker of task histories (``app/history_check.py``).

Each rule is shown on a legal history it accepts and an illegal one it
reports; the checker reads the database the same way, and it imports none
of the production readers it is meant to check.
"""

import ast
from pathlib import Path

import database
import history_check
import history_check_workflows
from history_check import check_task
from models import AgentMessage, AgentRun, BacklogItem, Company, Sprint, TaskWorkflowRun

DELIVERABLE = {
    "author": "Dev",
    "text": "Implemented it.\n```python path=src/a.py\nx = 1\n```",
}
APPROVAL = {"author": "QA", "text": "APPROVED: good"}
VERIFIED = [{"version": 1, "status": "verified"}]


def _task(status, *comments):
    return {"id": 1, "status": status, "comments": list(comments)}


def test_a_delivered_verified_and_approved_task_is_legal():
    assert check_task(_task("done", DELIVERABLE, APPROVAL), VERIFIED, []) == []


def test_done_needs_an_approval_or_a_person():
    assert check_task(_task("done", DELIVERABLE), VERIFIED, []) == [
        "done_without_approval"
    ]
    person = {"author": "user", "text": "Done by hand."}
    assert check_task(_task("done", DELIVERABLE, person), [], []) == []


def test_an_approval_needs_a_deliverable_before_it():
    gate = {"author": "Verifier", "text": "NEEDS WORK: x"}
    assert check_task(_task("done", gate, APPROVAL), VERIFIED, []) == [
        "approved_without_delivery: comment 1"
    ]


def test_an_approval_does_not_close_a_task_whose_delivery_was_not_verified():
    refuted = [
        {"version": 1, "status": "verified"},
        {"version": 2, "status": "refuted"},
    ]
    assert check_task(_task("done", DELIVERABLE, APPROVAL), refuted, []) == [
        "done_without_verified_delivery: latest run v2 is refuted"
    ]
    assert check_task(_task("done", DELIVERABLE, APPROVAL), [], []) == [
        "done_without_verified_delivery: no run recorded"
    ]
    # A person who closes it after the approval takes that decision.
    person = {"author": "user", "text": "Accepted."}
    assert check_task(_task("done", DELIVERABLE, APPROVAL, person), refuted, []) == []


def test_a_high_risk_hold_closes_only_through_a_person():
    hold = {
        "author": "System",
        "text": f"{history_check._RISK_HOLD} (authentication: a).",
    }
    accepted = {"author": "user", "text": "High-risk delivery accepted by a person."}
    assert (
        check_task(_task("done", DELIVERABLE, APPROVAL, hold, accepted), VERIFIED, [])
        == []
    )
    assert check_task(_task("done", DELIVERABLE, APPROVAL, hold), VERIFIED, []) == [
        "high_risk_done_without_person"
    ]
    assert check_task(_task("blocked", DELIVERABLE, APPROVAL, hold), VERIFIED, []) == []


def test_a_task_is_carried_over_once():
    note = {"author": "System", "text": "Carried over to sprint 2 as task 9."}
    assert check_task(_task("blocked", DELIVERABLE, note), [], []) == []
    assert check_task(_task("blocked", DELIVERABLE, note, note), [], []) == [
        "carried_twice: carried 2 times"
    ]


def test_a_decision_answers_an_escalation_of_its_own_task():
    escalation = {"id": 5, "kind": "escalation", "body": "blocked"}
    decision = {
        "id": 6,
        "kind": "decision",
        "body": "Triage decision: leave it for a person.\nAnswers escalation #5",
    }
    blocked = _task("blocked", DELIVERABLE)
    assert check_task(blocked, [], [escalation, decision]) == []
    stray = {**decision, "body": decision["body"].replace("#5", "#99")}
    assert check_task(blocked, [], [escalation, stray]) == [
        "decision_without_escalation: message 6 answers #99, which this task never had"
    ]
    unanswered = {**decision, "body": "Triage decision: leave it for a person."}
    assert check_task(blocked, [], [unanswered]) == [
        "decision_without_escalation: message 6 on a task never escalated"
    ]
    # QA's own decisions are not triage decisions.
    assert (
        check_task(blocked, [], [{"id": 7, "kind": "decision", "body": "APPROVED: ok"}])
        == []
    )


def test_the_database_is_read_the_same_way(sqlite_session, monkeypatch):
    monkeypatch.setattr(database, "engine", sqlite_session.get_bind())
    # The pinned workflows (slice 3), which the shared engine does not create.
    TaskWorkflowRun.__table__.create(sqlite_session.get_bind(), checkfirst=True)
    company = Company(company_name="History")
    sqlite_session.add(company)
    sqlite_session.commit()
    sqlite_session.refresh(company)
    sprint = Sprint(company_id=company.id, sprint_name="S", scope_size="S")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    sqlite_session.refresh(sprint)
    good = BacklogItem(
        sprint_id=sprint.id,
        title="good one",
        status="done",
        comments=[DELIVERABLE, APPROVAL],
    )
    bad = BacklogItem(
        sprint_id=sprint.id,
        title="bad one",
        status="done",
        comments=[DELIVERABLE, APPROVAL],
    )
    sqlite_session.add_all([good, bad])
    sqlite_session.commit()
    for item, status in ((good, "verified"), (bad, "refuted")):
        sqlite_session.add(
            AgentRun(
                company_id=company.id,
                external_ref=f"task-{item.id}",
                producer=history_check._TASK_WORKER,
                artifact_digest="d",
                artifact_size=1,
                status=status,
            )
        )
    stray = AgentMessage(
        company_id=company.id,
        sprint_id=sprint.id,
        backlog_item_id=good.id,
        from_name="ScrumMaster",
        from_role="ScrumMaster",
        kind="decision",
        body="Triage decision: leave it for a person.\nAnswers escalation #424242",
    )
    sqlite_session.add(stray)
    sqlite_session.commit()
    sqlite_session.refresh(stray)

    found = [
        v
        for v in history_check.check_database()
        if "(good one)" in v or "(bad one)" in v
    ]

    assert found == [
        (
            f"task {good.id} (good one): decision_without_escalation: message "
            f"{stray.id} answers #424242, which this task never had"
        ),
        f"task {bad.id} (bad one): done_without_verified_delivery: latest run v1 is refuted",
    ]


def test_it_imports_none_of_the_readers_it_checks():
    source = Path(history_check.__file__).read_text()
    source += "\n" + Path(history_check_workflows.__file__).read_text()
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not {m for m in imported if m.startswith("services")}


# --- a task the platform closed on evidence (docs/WORKFLOWS.md I6, slice 3) ---

NO_REVIEW = {"name": "acme.lean", "steps": [{"key": "p", "type": "produce"}]}
WITH_REVIEW = {
    **NO_REVIEW,
    "steps": [*NO_REVIEW["steps"], {"key": "q", "type": "review"}],
}
CLOSE_TEXT = {"author": "System", "text": "Closed on evidence: workflow acme.lean v1"}


def _close_on_evidence(graph=NO_REVIEW, *, actor="system", before=("delivered",)):
    sha = history_check_workflows._sha256(graph)
    events = [{"id": i, "kind": k, "actor": "system"} for i, k in enumerate(before)]
    close = {
        "id": 99,
        "kind": "closed_on_evidence",
        "actor": actor,
        "task_status": "done",
        "payload": {"workflow": {"graph_sha256": sha}},
    }
    return [*events, close], [{"graph": graph, "graph_sha256": sha}]


def test_a_task_closed_on_evidence_under_a_pinned_workflow_without_review_is_legal():
    events, pins = _close_on_evidence()
    task = _task("done", DELIVERABLE, CLOSE_TEXT)
    assert check_task(task, VERIFIED, [], {}, events, pins) == []


def test_each_rule_on_a_close_on_evidence_holds_on_its_own():
    task = _task("done", DELIVERABLE, CLOSE_TEXT)
    events, pins = _close_on_evidence(actor="QA")
    assert check_task(task, VERIFIED, [], {}, events, pins) == [
        "closed_on_evidence_not_by_system: event 99"
    ]
    events, pins = _close_on_evidence(before=())
    assert check_task(task, VERIFIED, [], {}, events, pins) == [
        "closed_on_evidence_without_delivery: event 99"
    ]
    events, pins = _close_on_evidence(before=("delivered", "risk_hold"))
    assert check_task(task, VERIFIED, [], {}, events, pins) == [
        "closed_on_evidence_over_hold: event 99"
    ]
    events, pins = _close_on_evidence()
    refuted = [{"version": 1, "status": "unverifiable"}]
    assert check_task(task, refuted, [], {}, events, pins) == [
        "closed_on_evidence_without_verified_run: event 99 (unverifiable)"
    ]
    assert check_task(task, VERIFIED, [], {}, events, []) == [
        "closed_on_evidence_without_pin: event 99"
    ]
    altered = [{**pins[0], "graph": WITH_REVIEW}]
    assert check_task(task, VERIFIED, [], {}, events, altered) == [
        "closed_on_evidence_digest_mismatch: event 99",
        "closed_on_evidence_with_review: event 99",
    ]
    events, pins = _close_on_evidence(WITH_REVIEW)
    assert check_task(task, VERIFIED, [], {}, events, pins) == [
        "closed_on_evidence_with_review: event 99"
    ]


def test_a_close_on_evidence_comment_without_its_event_closes_nothing():
    task = _task("done", DELIVERABLE, CLOSE_TEXT)
    assert check_task(task, VERIFIED, [], {}, [], []) == ["done_without_approval"]


# --- reviews in sequence under a pinned workflow (docs/WORKFLOWS.md slice 5) ---

TWO_REVIEWS = {
    **NO_REVIEW,
    "steps": [
        *NO_REVIEW["steps"],
        {"key": "q", "type": "review"},
        {"key": "a", "type": "review", "config": {"role": "Architect"}},
    ],
}


def _reviewed(id_, actor, status=None, step=None, verdict="approved"):
    payload = {"verdict": verdict, **({"workflow_step": step} if step else {})}
    return {
        "id": id_,
        "kind": "reviewed",
        "actor": actor,
        "task_status": status,
        "payload": payload,
    }


def _two_review_events(*approvals):
    delivered = {
        "id": 2,
        "kind": "delivered",
        "actor": "Developer",
        "task_status": "in_review",
    }
    claimed = {
        "id": 1,
        "kind": "claimed",
        "actor": "system",
        "task_status": "in_progress",
    }
    return [claimed, delivered, *approvals]


def test_with_several_reviews_done_only_after_every_review_approved():
    pins = [{"graph": TWO_REVIEWS, "start_event_id": 1}]
    task = _task("done", DELIVERABLE, APPROVAL)
    both = _two_review_events(
        _reviewed(3, "QA", step="q"), _reviewed(4, "Architect", "done")
    )
    assert check_task(task, VERIFIED, [], {}, both, pins) == []
    one = _two_review_events(_reviewed(3, "QA", "done"))
    assert check_task(task, VERIFIED, [], {}, one, pins) == [
        "done_before_every_review: event 3 closes after 1 of 2 reviews approved the delivery"
    ]
    # One reviewer approving twice is one review, never two.
    twice = _two_review_events(_reviewed(3, "QA", step="q"), _reviewed(4, "QA", "done"))
    assert check_task(task, VERIFIED, [], {}, twice, pins)[0].startswith(
        "done_before_every_review: event 4"
    )
    # A person decides on her own; one review is today's rule; no pin, no rule.
    person = {
        "id": 3,
        "kind": "approved_by_person",
        "actor": "person",
        "task_status": "done",
    }
    assert check_task(task, VERIFIED, [], {}, _two_review_events(person), pins) == []
    single = [{"graph": WITH_REVIEW, "start_event_id": 1}]
    assert check_task(task, VERIFIED, [], {}, one, single) == []
    assert check_task(task, VERIFIED, [], {}, one, []) == []


def test_a_review_before_the_last_never_dates_the_close_of_a_dependency():
    """#887: the first of two approvals read as the close of a task that
    closed only at the second."""
    at = "2026-12-17T10:{}:00".format
    counter = {
        "id": 19,
        "status": "in_review",
        "depends_on": [18],
        "comments": [
            {"author": "Developer", "text": "Counter done.", "created_at": at(30)}
        ],
    }
    events = [_reviewed(7, "QA", step="q"), _reviewed(8, "Architect", "done")]
    dependency = {
        "status": "done",
        "events": events,
        "comments": [
            {"author": "Developer", "text": "Greeting done.", "created_at": at(10)},
            {
                "author": "QA",
                "text": "APPROVED: ok",
                "created_at": at(20),
                "event_id": 7,
            },
            {
                "author": "Architect",
                "text": "APPROVED: ok",
                "created_at": at(40),
                "event_id": 8,
            },
        ],
    }
    assert check_task(counter, [], [], {18: dependency}) == [
        (
            f"worked_before_dependency: task 18 got done at {at(40)}, "
            f"after this task delivered at {at(30)}"
        )
    ]
    # Without the events, the thread alone reads the first approval, as before.
    assert check_task(counter, [], [], {18: {**dependency, "events": []}}) == []


# --- reviews side by side (docs/WORKFLOWS.md slice 7) ------------------------

SIDE_BY_SIDE = {
    **NO_REVIEW,
    "steps": [
        *NO_REVIEW["steps"],
        {"key": "q", "type": "review", "after": ["p"]},
        {"key": "a", "type": "review", "after": ["p"], "config": {"role": "Architect"}},
    ],
}


def test_reviews_side_by_side_close_only_on_every_branch_and_no_send_back():
    pins = [{"graph": SIDE_BY_SIDE, "start_event_id": 1}]
    task = _task("done", DELIVERABLE, APPROVAL)
    # The branches answer in any order; the join's close is the last one's.
    joined = _two_review_events(
        _reviewed(3, "Architect", step="a"), _reviewed(4, "QA", "done")
    )
    assert check_task(task, VERIFIED, [], {}, joined, pins) == []
    # A close over a branch that sent the work back breaks the join.
    over = _two_review_events(
        _reviewed(3, "Architect", step="a", verdict="needs_work"),
        _reviewed(4, "QA", "done"),
    )
    assert check_task(task, VERIFIED, [], {}, over, pins) == [
        "done_before_every_review: event 4 closes after 1 of 2 reviews approved the delivery",
        "done_over_needs_work: event 4 closes the delivery Architect sent back",
    ]
    # A person decides on her own, as for every rule of the checker.
    person = {"id": 4, "kind": "approved_by_person", "actor": "person"}
    mine = _two_review_events(
        _reviewed(3, "Architect", step="a", verdict="needs_work"),
        {**person, "task_status": "done"},
    )
    assert check_task(task, VERIFIED, [], {}, mine, pins) == []
