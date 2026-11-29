"""The Verifier holds a whole-file shrink for a person (issue #782).

``file_loss.checks_and_holds`` gives ``verify_agent_run`` the
``tests_removed`` and ``file_shrink`` checks and their hold reasons; a run
links to its task as ``task-<backlog item id>`` (``file_shrink.task_context``).
"""

from __future__ import annotations

from collections import Counter

from services.evidence import file_loss, file_shrink, tests_removed
from test_file_shrink import _AFTER, _BEFORE, _written


class _Run:
    external_ref = None
    company_id = None


def test_a_shrink_is_a_check_and_a_hold_with_the_edit_block_hint(monkeypatch):
    monkeypatch.setattr(tests_removed, "born_in_task", lambda *a: Counter())
    evidence = {"workspace_writes": [_written("src/big.py", _BEFORE, _AFTER)]}
    checks, holds = file_loss.checks_and_holds(None, _Run(), evidence)
    (shrink,) = [c for c in checks if c["name"] == file_shrink.CHECK_NAME]
    assert shrink["outcome"] == "refuted" and shrink["held"] is True
    ((reason, area),) = holds
    assert area == file_shrink.HOLD_AREA == "files"
    assert "src/big.py" in reason and "edit blocks" in reason


def test_a_run_with_no_task_reference_releases_and_creates_nothing():
    assert file_shrink.task_context(None, _Run()) == (set(), set())


def test_a_file_the_task_names_to_shrink_is_released(sqlite_session):
    from models import BacklogItem, Company, Sprint

    company = Company(company_name="Shrink")
    sqlite_session.add(company)
    sqlite_session.commit()
    sprint = Sprint(company_id=company.id, sprint_name="S", scope_size="S")
    sqlite_session.add(sprint)
    sqlite_session.commit()
    item = BacklogItem(
        sprint_id=sprint.id, title="Split big.py into two modules", status="todo"
    )
    sqlite_session.add(item)
    sqlite_session.commit()
    run = _Run()
    run.external_ref = f"task-{item.id}"
    released, _created = file_shrink.task_context(sqlite_session, run)
    assert "big.py" in released or "big" in released


def _task_run(session, title: str) -> _Run:
    from models import BacklogItem, Company, Sprint

    company = Company(company_name="Loss")
    session.add(company)
    session.commit()
    sprint = Sprint(company_id=company.id, sprint_name="S", scope_size="S")
    session.add(sprint)
    session.commit()
    item = BacklogItem(sprint_id=sprint.id, title=title, status="todo")
    session.add(item)
    session.commit()
    run = _Run()
    run.external_ref = f"task-{item.id}"
    return run


_TESTS = "".join(f"def test_{i}():\n    assert True\n\n\n" for i in range(3))


def test_a_test_file_rewritten_whole_is_sent_back_not_held(sqlite_session, monkeypatch):
    monkeypatch.setattr(tests_removed, "born_in_task", lambda *a: Counter())
    run = _task_run(sqlite_session, "Add a resize option to the image API")
    evidence = {"workspace_writes": [_written("tests/test_image.py", _TESTS, "")]}

    checks, holds = file_loss.checks_and_holds(sqlite_session, run, evidence)

    (lost,) = [c for c in checks if c["name"] == tests_removed.CHECK_NAME]
    assert lost["outcome"] == "refuted" and len(lost["sent_back"]) == 3
    assert all(area != tests_removed.HOLD_AREA for _reason, area in holds)


def test_a_task_that_asks_to_remove_tests_is_held_for_a_person(
    sqlite_session, monkeypatch
):
    monkeypatch.setattr(tests_removed, "born_in_task", lambda *a: Counter())
    run = _task_run(sqlite_session, "Delete the tests of the retired v1 API")
    evidence = {"workspace_writes": [_written("tests/test_image.py", _TESTS, "")]}

    checks, holds = file_loss.checks_and_holds(sqlite_session, run, evidence)

    (lost,) = [c for c in checks if c["name"] == tests_removed.CHECK_NAME]
    assert lost["outcome"] == "pass" and lost["sent_back"] == []
    assert [area for _reason, area in holds] == [tests_removed.HOLD_AREA]
