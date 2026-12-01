"""One rework budget per task, QA shown the Verifier's checks, and reworks that
ask for edits (issue #766, ``docs/design/target/05-acceptance.md``); QA's
decision on each change the task did not ask for (issue #782, point 2,
``loop/worker/scope_review``; the decisions themselves in
``test_out_of_scope.py``).

Sprint 3's task 18 was sent back nine times: the quality gate, the delivery
gate and QA each counted their own two requests. QA never saw the tests'
outcome, and every rework asked for every file in full, so each attempt
rewrote what the branch already held.
"""

from __future__ import annotations

import pytest
from config import settings
from models import BacklogItem
from models.agent_run import TASK_WORKER_PRODUCER, AgentRun, Verification
from services.loop.worker import qa_review, review_evidence, review_prompt, scope_review
from services.tasks import task_events, task_projection
from services.tasks.board import DELIVERY_GATE_AUTHOR
from test_task_event_decisions import (
    DELIVERABLE,
    _company,
    _item,
    _kinds,
    _review,
    _sprint,
    _verified_run,
    db,  # noqa: F401 - the fixture
)


def _record(session, item):
    return task_projection.record_of(session, item)


def test_the_budget_counts_every_cause_and_a_person_resets_it(db):  # noqa: F811
    item = _item(db, _sprint(db, _company(db)))
    for actor, author in (
        ("gate", DELIVERY_GATE_AUTHOR),
        ("gate", "Quality gate"),
        ("QA", "QA"),
    ):
        task_events.record(
            db, item, "reviewed", actor, author=author, text="NEEDS WORK: again"
        )
    db.commit()
    db.refresh(item)
    assert _record(db, item).reworks() == 3

    task_events.record(db, item, "sent_back", task_events.PERSON, text="Try again")
    db.commit()
    db.refresh(item)
    assert _record(db, item).reworks() == 0


def test_the_third_cause_s_request_ends_the_budget(db, monkeypatch):  # noqa: F811
    """Task 18's sequence: the gate, then QA, then the gate again, then QA
    says needs work: with three reworks spent the task is blocked."""
    monkeypatch.setattr(qa_review, "MAX_REWORKS", 3)
    company = _company(db)
    item = _item(db, _sprint(db, company))
    for actor, author in (
        ("gate", DELIVERY_GATE_AUTHOR),
        ("QA", "QA"),
        ("gate", DELIVERY_GATE_AUTHOR),
    ):
        task_events.record(
            db, item, "reviewed", actor, author=author, text="NEEDS WORK: tests fail"
        )
    task_events.record(
        db,
        item,
        "delivered",
        "Developer",
        author="Dev",
        text=DELIVERABLE,
        status="in_review",
    )
    db.commit()
    _verified_run(db, company, item)

    _review(monkeypatch, db, item.id, "NEEDS WORK: still failing")

    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "blocked"


def test_max_reworks_is_read_and_the_old_name_still_works_for_a_release(monkeypatch):
    monkeypatch.setattr(settings, "MAX_REWORKS", None)
    monkeypatch.setattr(settings, "AUTOPILOT_MAX_REWORK_CYCLES", None)
    assert qa_review._max_reworks() == qa_review.DEFAULT_MAX_REWORKS == 3
    monkeypatch.setattr(settings, "AUTOPILOT_MAX_REWORK_CYCLES", 5)
    assert qa_review._max_reworks() == 5
    monkeypatch.setattr(settings, "MAX_REWORKS", 2)
    assert qa_review._max_reworks() == 2


def test_qa_is_shown_the_checks_and_the_end_of_the_test_output(db):  # noqa: F811
    company = _company(db)
    item = _item(db, _sprint(db, company))
    _verified_run(db, company, item)
    verification = review_evidence.latest(db, company.id, item.id)
    verification.verdict = "refuted"
    verification.checks = [
        {"name": "tests_run", "outcome": "refuted", "observation": "`pytest` exited 1"}
    ]
    verification.evidence = {
        "test_run": {
            "command": "pytest",
            "exit_code": 1,
            "output_tail": "FAILED tests/test_a.py::test_x - assert 1 == 2",
        },
        "command_runs": [
            {
                "kind": "suite",
                "folder": "frontend",
                "command": "npm test",
                "exit_code": 0,
                "output_tail": "12 passed",
            }
        ],
    }
    db.add(verification)
    db.commit()

    text = review_evidence.section(db, company.id, item.id)

    assert review_evidence.HEADER in text and "Verdict: refuted" in text
    assert "- tests_run: refuted — `pytest` exited 1" in text
    assert "FAILED tests/test_a.py::test_x" in text
    assert "Suite in frontend/ `npm test` exited 0" in text and "12 passed" in text
    assert "not settled by your review" in text


def test_the_review_prompt_carries_the_observations(db, monkeypatch):  # noqa: F811
    company = _company(db)
    sprint = _sprint(db, company)
    item = _item(db, sprint)
    _verified_run(db, company, item)
    prompt = review_prompt.build(
        db, item, sprint, {"name": "QA", "role": "QA"}, DELIVERABLE, 0
    )
    assert review_evidence.HEADER in prompt
    assert "- files_written: pass" in prompt
    assert prompt.index(review_evidence.HEADER) < prompt.index("APPROVED:")


def test_no_verification_no_section(db):  # noqa: F811
    company = _company(db)
    item = _item(db, _sprint(db, company))
    assert review_evidence.section(db, company.id, item.id) == ""


@pytest.mark.parametrize("module", ["quality_gate", "review", "qa_review"])
def test_rework_instructions_ask_for_edits_not_whole_files(module):
    import importlib
    import inspect

    source = inspect.getsource(
        importlib.import_module(f"services.loop.worker.{module}")
    )
    assert "every file in full" not in source
    assert "changed file in full" not in source
    assert "change only what this problem needs" in qa_review.EDIT_INSTRUCTION


# --- QA decides each change the task did not ask for (issue #782) -----------

SCOPE_TASK = "Apply the named page widths (page-narrow, page-wide) to every page"
# The Verifier's ``out_of_scope`` check as the verification row records it
# (its computation is tested in ``test_out_of_scope.py``): the loop reads the
# recorded check, it never recomputes it.
SCOPE_CHECK = {
    "name": "out_of_scope",
    "outcome": "pass",
    "held": False,
    "observation": "1 block(s) the task does not ask for",
    "blocks": [
        {
            "id": "S1",
            "path": "frontend/src/styles/index.css",
            "kind": "changed",
            "line": 8,
            "removed": 1,
            "added": 1,
            "first_lines": [".badge-priority-low { @apply text-gray-400; }"],
            "hunk": [
                "-.badge-priority-low { @apply text-gray-400; }",
                "+.badge-priority-low { @apply text-gray-500; }",
            ],
        }
    ],
}


def _delivered_with_a_block(db, title):  # noqa: F811
    company = _company(db)
    sprint = _sprint(db, company)
    item = _item(db, sprint, title=title)
    task_events.record(
        db, item, "delivered", "Developer", author="Dev", text=DELIVERABLE,
        status="in_review",
    )  # fmt: skip
    db.commit()
    _verified_run(db, company, item)
    verification = review_evidence.latest(db, company.id, item.id)
    verification.checks = [*verification.checks, SCOPE_CHECK]
    db.add(verification)
    db.commit()
    return sprint, item


def _reviewed_payload(db, item_id):  # noqa: F811
    events = task_events.for_task(db, item_id)
    return [e for e in events if e.event_type == "reviewed"][-1].payload


def test_the_review_prompt_lists_the_blocks_with_their_hunks(db):  # noqa: F811
    sprint, item = _delivered_with_a_block(db, f"{SCOPE_TASK} P")
    prompt = review_prompt.build(
        db, item, sprint, {"name": "QA", "role": "QA"}, DELIVERABLE, 0
    )
    assert scope_review.HEADER in prompt and "+.badge-priority-low" in prompt


def test_qa_s_send_back_sends_the_delivery_back_with_the_block(db, monkeypatch):  # noqa: F811
    _, item = _delivered_with_a_block(db, f"{SCOPE_TASK} A")
    _review(monkeypatch, db, item.id, "APPROVED: ok\nSCOPE S1: SEND BACK — revert")
    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "todo"
    payload = _reviewed_payload(db, item.id)
    assert payload["verdict"] == "needs_work"
    assert payload["scope_decisions"][0]["decision"] == "send_back"
    assert "S1 frontend/src/styles/index.css:8" in str(payload)


def test_an_approval_leaving_a_block_undecided_is_a_failed_review(db, monkeypatch):  # noqa: F811
    _, item = _delivered_with_a_block(db, f"{SCOPE_TASK} B")
    _review(monkeypatch, db, item.id, "APPROVED: all good")
    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "in_review"
    assert _kinds(db, item.id)[-1] == "review_failed"


def test_accepting_every_block_closes_the_task(db, monkeypatch):  # noqa: F811
    _, item = _delivered_with_a_block(db, f"{SCOPE_TASK} C")
    _review(monkeypatch, db, item.id, "APPROVED: ok\nSCOPE S1: ACCEPT — asked for")
    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "done"
    assert _reviewed_payload(db, item.id)["scope_decisions"][0]["decision"] == "accept"


def _rework_run(db, sprint, item, checks=None):  # noqa: F811
    """A second attempt's run, verified, whose own diff lists no block."""
    run = AgentRun(
        company_id=sprint.company_id,
        external_ref=f"task-{item.id}",
        producer=TASK_WORKER_PRODUCER,
        version=2,
        claims={"files": ["src/a.py"]},
        artifact_digest="d",
        artifact_size=1,
        status="verified",
    )
    db.add(run)
    db.commit()
    rows = checks or [{"name": "files_written", "outcome": "pass"}]
    db.add(Verification(company_id=sprint.company_id, agent_run_id=run.id,
                        verdict="verified", checks=rows))  # fmt: skip
    db.commit()


def _branch(*files, truncated=False):
    return {"ok": True, "files": list(files), "truncated": truncated}


def test_a_block_an_earlier_attempt_made_stays_open_until_accepted_or_gone(db):  # noqa: F811
    """A rework writes only what it touches: the first attempt's block is still
    on the task branch, so it is still QA's to decide (Copilot on #806)."""
    sprint, item = _delivered_with_a_block(db, f"{SCOPE_TASK} R")
    _rework_run(db, sprint, item)
    company = sprint.company_id
    (block,), overflow = scope_review.pending(db, company, item.id, None)
    assert block["id"] == "S1" and block["path"] == "frontend/src/styles/index.css"
    assert overflow is None
    # The daemon's diff still has its lines, or cannot say: it stays open.
    css = {"path": "frontend/src/styles/index.css", "patch": "@@\n" + block["hunk"][1]}
    other = {"path": "src/a.py", "patch": "+x"}
    for reply in (_branch(css, other), _branch(other, truncated=True)):
        assert scope_review.pending(db, company, item.id, reply)[0]
    # The whole list leaves the file out, or its patch lost the lines: gone.
    reverted = {**css, "patch": "+.badge-priority-low { @apply text-gray-400; }"}
    for reply in (_branch(other), _branch(reverted, other)):
        assert scope_review.pending(db, company, item.id, reply)[0] == []
    # QA accepted it in an earlier review: closed whatever the branch says.
    task_events.record(
        db, item, "reviewed", "QA", author="QA", text="NEEDS WORK: tests",
        payload={"verdict": "needs_work", "scope_decisions": [
            {"key": block["key"], "decision": "accept"}]},
    )  # fmt: skip
    db.commit()
    assert scope_review.pending(db, company, item.id, None)[0] == []


def test_a_plain_approval_after_a_rework_does_not_ship_an_earlier_block(
    db,  # noqa: F811
    monkeypatch,
):
    sprint, item = _delivered_with_a_block(db, f"{SCOPE_TASK} D")
    _rework_run(db, sprint, item)
    _review(monkeypatch, db, item.id, "APPROVED: the rework fixed the tests")
    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "in_review"
    assert _kinds(db, item.id)[-1] == "review_failed"


def test_more_open_blocks_than_qa_decides_hold_an_approval_for_a_person(db):  # noqa: F811
    sprint, item = _delivered_with_a_block(db, f"{SCOPE_TASK} O")
    many = [
        {**SCOPE_CHECK["blocks"][0], "id": f"S{i}", "line": i} for i in range(1, 12)
    ]
    for block in many:
        block["hunk"] = [f"+.rule-{block['line']} {{ top: 1px; }}"]
    _rework_run(db, sprint, item, [{**SCOPE_CHECK, "blocks": many}])
    listed, overflow = scope_review.pending(db, sprint.company_id, item.id, None)
    assert len(listed) == 10 and "12 changes the task does not ask for" in overflow
    held = scope_review.held(None, overflow)
    assert held["tier"] == "high" and held["reasons"][0].startswith("scope: ")


def test_a_check_recorded_before_ids_is_still_decided(db, monkeypatch):  # noqa: F811
    """A verification stored before blocks had ids (a review in flight at the
    deployment): its blocks get ids, never dropped (Copilot on #806)."""
    sprint, item = _delivered_with_a_block(db, f"{SCOPE_TASK} L")
    legacy = {"path": "src/index.css", "removed": 48, "first_lines": [".rbc-0 {"]}
    _rework_run(db, sprint, item, [{"name": "out_of_scope", "blocks": [legacy]}])
    listed, _ = scope_review.pending(db, sprint.company_id, item.id, None)
    assert listed[0]["path"] == "src/index.css"
    _review(monkeypatch, db, item.id, "APPROVED: fine")
    db.expire_all()
    assert _kinds(db, item.id)[-1] == "review_failed"
