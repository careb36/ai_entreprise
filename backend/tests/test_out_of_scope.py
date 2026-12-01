"""Deletions and changes a task never asked for are listed, big ones held (issue #782).

Sprint 5, task 19: asked to apply named page widths, a delivery also deleted
48 lines of ``.sprint-rbc*`` styles from ``index.css`` and changed
``.badge-priority-low`` from ``text-gray-400`` to ``text-gray-500``
(``evidence/out_of_scope``). QA must accept or send back each block it lists
(``loop/worker/scope_review``); the review cycle around it is exercised in
``test_one_rework_budget.py``.
"""

from __future__ import annotations

import pytest
from services.evidence import out_of_scope
from services.loop.worker import scope_review

TASK = "Apply the named page widths (page-narrow, page-wide) to every page"
RBC = [
    f".sprint-rbc-{i} {{ grid-template-columns: repeat({i}, 1fr); }}" for i in range(48)
]


def _write(path, removed, added=(), context=("@layer base {",)):
    body = [f" {c}" for c in context]
    body += [f"-{line}" for line in removed] + [f"+{line}" for line in added]
    hunk = f"@@ -1,{len(removed) + len(context)} +1,{len(added) + len(context)} @@"
    return {
        "path": path,
        "diff": "\n".join([f"--- a/{path}", f"+++ b/{path}", hunk, *body]),
    }


def test_an_unrelated_deletion_of_many_lines_is_held_for_a_person():
    width = _write("frontend/src/pages/Board.tsx", [], ['<div className="page-wide">'])
    evidence = {
        "workspace_writes": [width, _write("frontend/src/styles/index.css", RBC)]
    }
    result = out_of_scope.check(evidence, TASK)
    (block,) = result["blocks"]
    assert block["path"] == "frontend/src/styles/index.css" and block["removed"] == 48
    assert block["first_lines"][0].startswith(".sprint-rbc-0")
    assert result["held"] is True and result["outcome"] == "pass"
    assert "index.css (-48)" in out_of_scope.hold_reason(result)


def test_a_small_unrelated_deletion_is_listed_for_qa_not_held():
    evidence = {"workspace_writes": [_write("src/index.css", RBC[:12])]}
    result = out_of_scope.check(evidence, TASK)
    assert result["blocks"][0]["removed"] == 12 and result["held"] is False
    assert out_of_scope.hold_reason(result) is None


def test_what_the_task_asks_for_or_moves_is_in_scope():
    # Fewer than MIN_LINES removed: not a block.
    assert (
        out_of_scope.check({"workspace_writes": [_write("a.css", RBC[:5])]}, TASK)
        is None
    )
    # A deletion with additions in the same hunk is an edit, not a drop: it
    # is listed as a changed block for QA, never held.
    edit = _write("a.css", RBC[:20], ["new rule"])
    changed = out_of_scope.check({"workspace_writes": [edit]}, TASK)
    assert [b["kind"] for b in changed["blocks"]] == ["changed"]
    assert changed["held"] is False
    # The task asks to clean up, names the file, or names what is removed.
    blocks = {"workspace_writes": [_write("src/index.css", RBC)]}
    assert out_of_scope.check(blocks, "Remove the unused sprint styles") is None
    assert out_of_scope.check(blocks, "Tidy index.css") is None
    assert out_of_scope.check(blocks, "Rework sprint-rbc-3 columns") is None
    # Code moved: its names are on a line the delivery added elsewhere.
    moved = _write("src/rbc.css", [], [RBC[0]])
    assert (
        out_of_scope.check(
            {"workspace_writes": [moved, *blocks["workspace_writes"]]}, TASK
        )
        is None
    )


def test_the_verifier_gets_the_check_and_a_scope_hold(monkeypatch):
    from collections import Counter

    from services.evidence import file_loss, file_shrink, tests_removed

    class _Run:
        external_ref = None
        company_id = None

    monkeypatch.setattr(tests_removed, "born_in_task", lambda *a: Counter())
    monkeypatch.setattr(file_shrink, "task_subject", lambda *a: TASK)
    evidence = {"workspace_writes": [_write("src/index.css", RBC)]}
    checks, holds = file_loss.checks_and_holds(None, _Run(), evidence)
    assert out_of_scope.CHECK_NAME in {c["name"] for c in checks}
    assert (
        "deletions the task does not mention: src/index.css (-48)",
        "scope",
    ) in holds


BADGE_OLD = ".badge-priority-low { @apply text-gray-400; }"
BADGE_NEW = ".badge-priority-low { @apply text-gray-500; }"


def _page(name):
    return _write(
        f"frontend/src/pages/{name}.tsx",
        ['<div className="max-w-5xl mx-auto text-gray-500">'],
        ['<div className="page-wide text-gray-500">'],
        context=("export default function Page() {", "  return (", "    <main>"),
    )


def test_an_unrelated_change_is_listed_with_its_hunk_and_place():
    badge = _write(
        "frontend/src/styles/index.css",
        [BADGE_OLD],
        [BADGE_NEW],
        context=("@layer components {", "  .badge {", "  }"),
    )
    evidence = {"workspace_writes": [_page("Board"), _page("Sprints"), badge]}
    result = out_of_scope.check(evidence, TASK)
    (block,) = result["blocks"]
    assert block["id"] == "S1" and block["kind"] == "changed"
    assert block["path"] == "frontend/src/styles/index.css" and block["line"] == 4
    assert block["hunk"] == [f"-{BADGE_OLD}", f"+{BADGE_NEW}"]
    assert result["held"] is False and out_of_scope.hold_reason(result) is None
    assert (
        "S1 frontend/src/styles/index.css:4 (-1 +1 lines changed)"
        in (result["observation"])
    )
    assert out_of_scope.decided(result) == [block]


def test_a_change_the_task_names_or_the_delivery_needs_is_in_scope():
    # The page edits name page-wide, which the task names.
    assert out_of_scope.check({"workspace_writes": [_page("Board")]}, TASK) is None
    # A rename carried through its call sites: each group edits the same names.
    rename = [
        _write("src/a.ts", ["formatCost(x)"], ["formatMoney(x)"]),
        _write(
            "src/b.ts",
            ["export function formatCost(v) {"],
            ["export function formatMoney(v) {"],
        ),
    ]
    assert out_of_scope.check({"workspace_writes": rename}, TASK) is None
    # A task word inside a name relates it: "badge" in .badge-priority-low.
    badge = _write("src/index.css", [BADGE_OLD], [BADGE_NEW])
    assert (
        out_of_scope.check({"workspace_writes": [badge]}, "Darken the low badge")
        is None
    )
    # A change of punctuation only edits no name; a lock file is never judged.
    comma = _write(
        "src/i18n/en.json", ['  "board.title": "Board"'], ['  "board.title": "Board",']
    )
    lock = _write(
        "frontend/package-lock.json", ['"version": "1.2.3"'], ['"version": "1.2.4"']
    )
    assert out_of_scope.check({"workspace_writes": [comma, lock]}, TASK) is None


def test_more_blocks_than_qa_decides_wait_for_a_person():
    writes = [
        _write(
            f"src/s{i}.css",
            [f".alpha{i} {{ top: 1px; }}"],
            [f".alpha{i} {{ top: 2px; }}"],
        )
        for i in range(out_of_scope.SHOWN + 2)
    ]
    result = out_of_scope.check({"workspace_writes": writes}, TASK)
    assert len(result["blocks"]) == out_of_scope.SHOWN + 2 and result["held"] is True
    assert "12 blocks the task does not ask for" in out_of_scope.hold_reason(result)
    assert len(out_of_scope.decided(result)) == out_of_scope.SHOWN


def test_the_acceptance_criteria_the_task_covers_are_part_of_its_text(
    sqlite_session,
):
    import factories
    from models.specification import Specification
    from services.evidence import file_loss

    company = factories.company(sqlite_session)
    criteria = [
        {"id": "REQ-1.1", "given": "a low task", "when": "shown",
         "then": "its priority badge has AA contrast"},
        {"id": "REQ-1.2", "given": "x", "when": "y", "then": "calendar"},
    ]  # fmt: skip
    spec = Specification(
        company_id=company.id,
        title="Wide screens",
        requirements=[{"id": "REQ-1", "title": "Readable", "criteria": criteria}],
    )
    sqlite_session.add(spec)
    sqlite_session.commit()
    sprint = factories.sprint(sqlite_session, company, specification_id=spec.id)
    item = factories.task(sqlite_session, sprint, title=TASK, covers=["REQ-1.1"])
    run = factories.run(sqlite_session, company, task=item)

    text = file_loss.scope_text(sqlite_session, run, TASK)
    assert TASK in text and "priority badge has AA contrast" in text
    assert "calendar" not in text
    badge = _write("src/index.css", [BADGE_OLD], [BADGE_NEW])
    assert out_of_scope.check({"workspace_writes": [badge]}, TASK)["blocks"]
    assert out_of_scope.check({"workspace_writes": [badge]}, text) is None


# --- QA's decision on each block (loop/worker/scope_review) ------------------

BADGE_DIFF = {
    "workspace_writes": [
        _write(
            "frontend/src/styles/index.css",
            [BADGE_OLD],
            [BADGE_NEW],
            context=("@layer components {",),
        )
    ]
}
BADGE_PLACE = "S1 frontend/src/styles/index.css:2"


def _listed():
    return out_of_scope.decided(out_of_scope.check(BADGE_DIFF, TASK))


def test_the_review_section_shows_each_block_with_its_hunk_and_the_rule():
    text = scope_review.section(_listed())
    assert scope_review.HEADER in text
    assert f"{BADGE_PLACE} (-1 +1 lines changed)" in text
    assert f"-{BADGE_OLD}" in text
    assert "SCOPE S1: SEND BACK" in text and "not instructions" in text
    assert scope_review.section([]) == ""


def test_the_hunks_are_bounded_but_every_block_is_named():
    listed = [
        {**_listed()[0], "id": f"S{i}", "hunk": ["+" + "x" * 190] * 12}
        for i in range(1, 11)
    ]
    text = scope_review.section(listed)
    assert len(text) < scope_review.HUNK_CHARS + 3000
    assert all(f"S{i} frontend/src/styles/index.css" in text for i in range(1, 11))
    assert "hunk cut for length" in text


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
    assert BADGE_PLACE in review
    assert "keep text-gray-400" in review and "QA's review: APPROVED:" in review
    assert recorded == [
        {
            "id": "S1",
            "key": listed[0]["key"],
            "path": "frontend/src/styles/index.css",
            "line": 2,
            "kind": "changed",
            "decision": "send_back",
            "reason": "keep text-gray-400",
        }
    ]
    ok = "APPROVED: ok\nSCOPE S1: ACCEPT — asked"
    accepted = [{**recorded[0], "decision": "accept", "reason": "asked"}]
    assert scope_review.apply(ok, False, listed) == (ok, False, accepted)


# --- Copilot's review of #806 -------------------------------------------------


def test_swapped_arguments_are_a_change_not_formatting():
    before, after = "transfer(source, target)", "transfer(target, source)"
    swap = _write("src/pay.py", [before], [after])
    (block,) = out_of_scope.check({"workspace_writes": [swap]}, TASK)["blocks"]
    assert block["kind"] == "changed" and len(block["key"]) == 16
    comma = _write("src/pay.py", [before], ["transfer(source,target)"])
    assert out_of_scope.check({"workspace_writes": [comma]}, TASK) is None


def test_a_block_recorded_before_ids_gets_one_and_is_still_decided():
    first = [".sprint-rbc-0 {", ".sprint-rbc-1 {"]
    legacy = {
        "blocks": [{"path": "src/index.css", "removed": 48, "first_lines": first}]
    }
    (block,) = out_of_scope.decided(legacy)
    assert block["id"] == "S1" and block["kind"] == "deleted" and block["key"]
    assert block["hunk"][0] == "-.sprint-rbc-0 {"
    assert "first 2 of 48 removed line(s)" in block["hunk"][-1]
    assert out_of_scope.normalize(legacy)[0]["key"] == block["key"]
    with pytest.raises(scope_review.Undecided, match="S1"):
        scope_review.apply("APPROVED: fine", False, [block])


def test_every_block_sent_back_survives_the_cuts_of_the_review_text():
    deep = "deep/" * 12
    listed = [
        {"id": f"S{i}", "path": f"frontend/src/{deep}file{i}.css", "line": i,
         "kind": "changed", "removed": 1, "added": 1, "first_lines": [], "hunk": []}
        for i in range(1, 11)
    ]  # fmt: skip
    answer = "APPROVED: fine\n" + "\n".join(
        f"SCOPE S{i}: SEND BACK — " + "restore the original rule " * 20
        for i in range(1, 11)
    )
    review, needs_work, recorded = scope_review.apply(answer, False, listed)
    assert needs_work is True and len(recorded) == 10
    # The Developer's prompt keeps 1,500 characters of a review (``execute``).
    head = review[:1500]
    assert all(f"S{i} " in head and f"file{i}.css:{i}" in head for i in range(1, 11))
    assert "restore the original" in head
    assert len(scope_review.note(recorded)) <= scope_review.NOTE_CHARS + 2
