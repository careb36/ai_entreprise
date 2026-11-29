"""Deletions a task never asked for are listed, big ones held (issue #782).

Sprint 5, task 19: asked to apply named page widths, a delivery also deleted
48 lines of ``.sprint-rbc*`` styles from ``index.css``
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
    # A deletion with additions in the same hunk is an edit, not a drop.
    edit = _write("a.css", RBC[:20], ["new rule"])
    assert out_of_scope.check({"workspace_writes": [edit]}, TASK) is None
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
