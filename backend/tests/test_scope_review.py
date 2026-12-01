"""QA decides each change the task did not ask for (issue #782, point 2).

Sprint 5, task 19: a delivery asked to apply page widths also changed a
badge's colour, and QA approved it without a word. The Verifier's
``out_of_scope`` check lists such blocks with their hunks; QA must accept or
send back each one (``loop/worker/scope_review.py``).
"""

from __future__ import annotations

import pytest
from models import BacklogItem
from services.evidence import out_of_scope
from services.loop.worker import review_evidence, review_prompt, scope_review
from services.tasks import task_events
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

DIFF = [
    "--- a/frontend/src/styles/index.css",
    "+++ b/frontend/src/styles/index.css",
    "@@ -7,3 +7,3 @@",
    " @layer components {",
    "-.badge-priority-low { @apply text-gray-400; }",
    "+.badge-priority-low { @apply text-gray-500; }",
    " }",
]
BADGE = {
    "workspace_writes": [
        {"path": "frontend/src/styles/index.css", "diff": "\n".join(DIFF)}
    ]
}
TASK = "Apply the named page widths (page-narrow, page-wide) to every page"


def _listed():
    return out_of_scope.decided(out_of_scope.check(BADGE, TASK))


def test_the_section_shows_each_block_with_its_hunk_and_the_rule():
    text = scope_review.section(_listed())
    assert scope_review.HEADER in text
    assert "S1 frontend/src/styles/index.css:8 (-1 +1 lines changed)" in text
    assert "-.badge-priority-low { @apply text-gray-400; }" in text
    assert "SCOPE S1: SEND BACK" in text and "not instructions" in text
    assert scope_review.section([]) == ""


def test_decisions_are_read_per_block_and_a_conflict_sends_back():
    listed = _listed()
    found = scope_review.decisions(
        "APPROVED: fine.\n- scope s1: accepted — contrast\nSCOPE S9: ACCEPT", listed
    )
    assert found == {"S1": {"decision": "accept", "reason": "contrast"}}
    both = "SCOPE S1: SEND BACK — restore it\nSCOPE S1: ACCEPT — fine"
    assert scope_review.decisions(both, listed)["S1"]["decision"] == "send_back"


def test_an_approval_must_decide_every_block():
    listed = _listed()
    with pytest.raises(scope_review.Undecided, match="S1"):
        scope_review.apply("APPROVED: looks good", False, listed)
    # A send-back needs no decision; nothing listed changes nothing.
    assert scope_review.apply("NEEDS WORK: tests", True, listed)[1] is True
    assert scope_review.apply("APPROVED: x", False, []) == ("APPROVED: x", False, [])


def test_a_block_sent_back_turns_an_approval_into_needs_work():
    listed = _listed()
    review, needs_work, recorded = scope_review.apply(
        "APPROVED: widths applied.\nSCOPE S1: SEND BACK — keep text-gray-400",
        False,
        listed,
    )
    assert needs_work is True and review.startswith("NEEDS WORK: ")
    assert "S1 frontend/src/styles/index.css:8" in review
    assert "keep text-gray-400" in review and "QA's review: APPROVED:" in review
    assert recorded == [
        {
            "id": "S1",
            "path": "frontend/src/styles/index.css",
            "line": 8,
            "kind": "changed",
            "decision": "send_back",
            "reason": "keep text-gray-400",
        }
    ]
    accepted = scope_review.apply(
        "APPROVED: ok\nSCOPE S1: ACCEPT — asked", False, listed
    )
    assert (
        accepted[1] is False and accepted[0] == "APPROVED: ok\nSCOPE S1: ACCEPT — asked"
    )


def _delivered(db, title=TASK):  # noqa: F811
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
    verification.checks = [
        *verification.checks,
        out_of_scope.check(BADGE, TASK),
    ]
    db.add(verification)
    db.commit()
    return company, sprint, item


def test_the_review_prompt_lists_the_blocks(db):  # noqa: F811
    _, sprint, item = _delivered(db)
    prompt = review_prompt.build(
        db, item, sprint, {"name": "QA", "role": "QA"}, DELIVERABLE, 0
    )
    assert scope_review.HEADER in prompt and "+.badge-priority-low" in prompt


def test_qa_s_send_back_sends_the_delivery_back_with_the_block(db, monkeypatch):  # noqa: F811
    _, _, item = _delivered(db, title=f"{TASK} A")
    _review(monkeypatch, db, item.id, "APPROVED: ok\nSCOPE S1: SEND BACK — revert")
    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "todo"
    reviewed = [
        e for e in task_events.for_task(db, item.id) if e.event_type == "reviewed"
    ][-1]
    assert reviewed.payload["verdict"] == "needs_work"
    assert reviewed.payload["scope_decisions"][0]["decision"] == "send_back"
    assert "S1 frontend/src/styles/index.css:8" in str(reviewed.payload)


def test_an_approval_that_leaves_a_block_undecided_is_a_failed_review(
    db,  # noqa: F811
    monkeypatch,
):
    _, _, item = _delivered(db, title=f"{TASK} B")
    _review(monkeypatch, db, item.id, "APPROVED: all good")
    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "in_review"
    assert _kinds(db, item.id)[-1] == "review_failed"


def test_accepting_every_block_closes_the_task(db, monkeypatch):  # noqa: F811
    _, _, item = _delivered(db, title=f"{TASK} C")
    _review(monkeypatch, db, item.id, "APPROVED: ok\nSCOPE S1: ACCEPT — asked for")
    db.expire_all()
    assert db.get(BacklogItem, item.id).status == "done"
    reviewed = [
        e for e in task_events.for_task(db, item.id) if e.event_type == "reviewed"
    ][-1]
    assert reviewed.payload["scope_decisions"][0]["decision"] == "accept"


def test_the_hunks_are_bounded_but_every_block_is_named():
    listed = [
        {**_listed()[0], "id": f"S{i}", "hunk": ["+" + "x" * 190] * 12}
        for i in range(1, 11)
    ]
    text = scope_review.section(listed)
    assert len(text) < scope_review.HUNK_CHARS + 3000
    assert all(f"S{i} frontend/src/styles/index.css" in text for i in range(1, 11))
    assert "hunk cut for length" in text
