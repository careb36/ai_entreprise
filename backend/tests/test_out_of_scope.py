"""Deletions and changes a task never asked for are listed, big ones held (issue #782).

Sprint 5, task 19: asked to apply named page widths, a delivery also deleted
48 lines of ``.sprint-rbc*`` styles from ``index.css`` and changed
``.badge-priority-low`` from ``text-gray-400`` to ``text-gray-500``
(``evidence/out_of_scope``).
"""

from __future__ import annotations

from services.evidence import out_of_scope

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
