"""The Verifier's ``tests_removed`` check (``services/evidence/tests_removed.py``).

Design: ``docs/design/move-and-delete-files.md`` (Residual risk). In sprint 6
(2026-11-24) a Developer delivered a 642-line test file with empty content
(``additions 0, deletions 642``) and rewrote two others from memory; nothing
counted the tests that went. The check counts test definitions on the removed
and added lines of the diffs the daemon observed, over the whole delivery: a
name lost holds the task for a person (``risk_tier`` high), a test moved to
another file of the delivery passes, a test file with no diff to count is
unverifiable. The diffs come from the daemon's own functions
(``vscode-daemon/file_diff.py``, ``workspace_move.deliver_delete``), run for
real against ``tmp_path``.
"""

from __future__ import annotations

import hashlib
from collections import Counter

import file_diff  # the daemon's modules, on sys.path via conftest
import workspace_move
from fastapi.encoders import jsonable_encoder
from models.agent_run import AgentRun
from services.evidence import tests_removed
from services.evidence.verification import verify_agent_run
from verification_helpers import (
    _ingest,
    _make_company,
    _payload,
    _verify,
)

OLD = "".join(f"def test_{i}():\n    assert {i} == {i}\n\n\n" for i in range(4))


def _written(path: str, before: str | None, after: str) -> dict:
    """A ``written`` entry as the daemon's ``write_files`` reports it."""
    previous = None
    if before is not None:
        data = before.encode()
        previous = file_diff.Previous(hashlib.sha256(data).hexdigest(), data)
    return {
        "path": path,
        "status": "written",
        "sha256": hashlib.sha256(after.encode()).hexdigest(),
        **file_diff.describe_change(path, previous, after.encode()),
    }


def _deleted(tmp_path, path: str, content: str) -> dict:
    """A ``deleted`` entry from the daemon's own ``deliver_delete``."""
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    expected = hashlib.sha256(content.encode()).hexdigest()
    report = workspace_move.deliver_delete(
        tmp_path, target, {"delete": True, "sha256_expected": expected}, path
    )
    assert report["status"] == "deleted" and not target.exists()
    return report


def test_an_emptied_test_file_loses_its_tests_and_is_sent_back():
    write = _written("backend/tests/test_image.py", OLD, "")
    assert write["additions"] == 0 and write["deletions"] > 0

    result = tests_removed.check({"workspace_writes": [write]})

    assert result["outcome"] == "refuted" and result["held"] is False
    assert [t["name"] for t in result["removed"]] == [f"test_{i}" for i in range(4)]
    assert result["sent_back"] == result["removed"]
    assert "test_0 (backend/tests/test_image.py)" in result["observation"]
    assert tests_removed.SEND_BACK_INSTRUCTION in result["observation"]
    assert tests_removed.hold_reason(result) is None


def test_tests_rewritten_from_memory_lose_the_old_names():
    invented = "def test_something_else():\n    assert True\n"
    write = _written("tests/test_api.py", OLD, invented)

    result = tests_removed.check({"workspace_writes": [write]})

    assert sorted(t["name"] for t in result["removed"]) == [
        f"test_{i}" for i in range(4)
    ]


def test_tests_moved_to_another_file_of_the_delivery_pass(tmp_path):
    first, second = OLD[: len(OLD) // 2], OLD[len(OLD) // 2 :]
    writes = [
        _written("tests/test_a.py", None, first),
        _written("tests/test_b.py", "", second),
        _deleted(tmp_path, "tests/test_all.py", OLD),
    ]

    result = tests_removed.check({"workspace_writes": writes})

    assert result["outcome"] == "pass" and result["held"] is False
    assert result["removed"] == [] and tests_removed.hold_reason(result) is None
    assert "4 definition(s) removed, 4 added" in result["observation"]


def test_a_deleted_test_file_counts_its_tests(tmp_path):
    write = _deleted(tmp_path, "tests/test_all.py", OLD)
    assert write["change"] == "deleted" and write["previous_sha256"]

    result = tests_removed.check({"workspace_writes": [write]})

    assert result["held"] is True and len(result["removed"]) == 4
    assert result["outcome"] == "pass" and result["sent_back"] == []


def test_an_emptied_file_that_is_not_a_test_file_is_not_counted():
    write = _written("backend/app/image.py", OLD, "")

    assert tests_removed.check({"workspace_writes": [write]}) is None


def test_a_test_file_without_a_diff_is_unverifiable():
    write = {**_written("tests/test_a.py", OLD, ""), "diff": None}
    write["diff_omitted"] = "reply_size"

    result = tests_removed.check({"workspace_writes": [write]})

    assert result["outcome"] == "unverifiable"
    assert result["uncounted"] == [
        {"path": "tests/test_a.py", "reason": "no diff (reply_size)"}
    ]


def test_an_empty_deleted_file_and_a_new_test_file_need_no_diff(tmp_path):
    new = {**_written("tests/test_new.py", None, OLD), "diff": None}
    new["diff_omitted"] = "reply_size"
    writes = [_deleted(tmp_path, "tests/test_empty.py", ""), new]

    result = tests_removed.check({"workspace_writes": writes})

    assert result["outcome"] == "pass" and result["held"] is False


def test_javascript_tests_and_a_changed_signature_line():
    before = "it('renders', () => {});\ntest.skip(\"loads\", () => {});\n"
    after = "it('renders', async () => {});\n"
    py_before = "class TestX:\n    def test_a(self):\n        pass\n"
    py_after = "class TestX:\n    async def test_a(self, client):\n        pass\n"
    writes = [
        _written("src/App.test.tsx", before, after),
        _written("tests/x_test.py", py_before, py_after),
    ]

    result = tests_removed.check({"workspace_writes": writes})

    assert [t["name"] for t in result["removed"]] == ["loads"]


def test_the_verifier_holds_a_delivery_that_lost_tests(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    run = _ingest(test_client, monkeypatch, tmp_path, _payload(company_id)).json()
    # Through an edit block: not a whole-file rewrite, so a person decides.
    write = {**_written("backend/tests/test_image.py", OLD, ""), "edits_applied": 1}

    body = _verify(
        test_client, run["id"], company_id, {"workspace_writes": [write]}
    ).json()

    checks = {c["name"]: c for c in body["checks"]}
    assert checks["tests_removed"]["held"] is True
    assert checks["risk_tier"]["tier"] == "high"
    assert any("tests: tests removed" in r for r in checks["risk_tier"]["reasons"])


# ── A test the task wrote itself (task 21 of the #780 rerun) ─────────────────

FIRST = (
    "it('REQ-3.1 the KPI strip shows every KPI in one row from 2xl', () => {})\n"
    "it('REQ-3.2 the dashboard sets no page width of its own', () => {})\n"
)
REWORDED = (
    "it('REQ-3.1 the KPI strip puts every KPI in one row from 2xl', () => {})\n"
    "it('REQ-3.2 the dashboard uses page-container and no width of its own', "
    "() => {})\n"
)
WIDE = "frontend/src/pages/Dashboard.wideScreens.test.tsx"


def test_names_the_task_added_earlier_are_not_lost_when_reworded():
    born = tests_removed.diff_tests(WIDE, _written(WIDE, None, FIRST)["diff"])[1]
    result = tests_removed.check(
        {"workspace_writes": [_written(WIDE, FIRST, REWORDED)]},
        Counter(born),
    )

    assert result["held"] is False
    assert result["removed"] == []
    assert result["task_born"] == sorted(born)
    assert "the task's earlier attempts added" in result["observation"]
    assert tests_removed.hold_reason(result) is None


def test_a_project_test_is_lost_even_when_the_task_wrote_others():
    born = Counter({"REQ-3.1 the KPI strip shows every KPI": 1})
    result = tests_removed.check(
        {"workspace_writes": [_written("backend/tests/test_image.py", OLD, "")]},
        born,
    )

    assert result["outcome"] == "refuted"
    assert len(result["removed"]) == 4 == len(result["sent_back"])
    assert result["task_born"] == []


def _verify_as_platform(session, run_id, evidence):
    """The verification as the loop makes it: the evidence is the platform's
    observation, which the route never takes from a caller (issue #957)."""
    run = session.get(AgentRun, run_id)
    return jsonable_encoder(verify_agent_run(session, run, evidence))


def _deliver(session, test_client, monkeypatch, tmp_path, company_id, artifact, write):
    payload = _payload(company_id, external_ref="task-21", artifact=artifact)
    run = _ingest(test_client, monkeypatch, tmp_path, payload).json()
    return _verify_as_platform(session, run["id"], {"workspace_writes": [write]})


def test_the_verifier_reads_the_earlier_attempts_of_the_same_task(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    _deliver(
        sqlite_session,
        test_client,
        monkeypatch,
        tmp_path,
        company_id,
        "first",
        _written(WIDE, None, FIRST),
    )

    body = _deliver(
        sqlite_session,
        test_client,
        monkeypatch,
        tmp_path,
        company_id,
        "fourth",
        _written(WIDE, FIRST, REWORDED),
    )

    checks = {c["name"]: c for c in body["checks"]}
    assert checks["tests_removed"]["held"] is False
    assert len(checks["tests_removed"]["task_born"]) == 2
    assert not any(
        "tests: tests removed" in r for r in checks["risk_tier"].get("reasons", [])
    )


def test_another_tasks_earlier_tests_do_not_count(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    other = _payload(company_id, external_ref="task-7", artifact="first")
    run = _ingest(test_client, monkeypatch, tmp_path, other).json()
    _verify_as_platform(
        sqlite_session,
        run["id"],
        {"workspace_writes": [_written(WIDE, None, FIRST)]},
    )

    body = _deliver(
        sqlite_session,
        test_client,
        monkeypatch,
        tmp_path,
        company_id,
        "only",
        _written(WIDE, FIRST, REWORDED),
    )

    checks = {c["name"]: c for c in body["checks"]}
    # Another task's names are the project's: rewritten whole, they go back.
    assert checks["tests_removed"]["outcome"] == "refuted"
    assert len(checks["tests_removed"]["sent_back"]) == 2


# ── Sent back when the Developer rewrote a test file (issue #782, point 4) ───


def test_a_test_lost_through_an_edit_block_is_held_not_sent_back():
    write = {**_written("tests/test_api.py", OLD, ""), "edits_applied": 2}

    result = tests_removed.check({"workspace_writes": [write]})

    assert result["outcome"] == "pass" and result["held"] is True
    assert result["sent_back"] == []
    assert "test_0" in tests_removed.hold_reason(result)


def test_a_test_lost_through_the_edit_tool_is_held_not_sent_back():
    evidence = {
        "workspace_writes": [_written("tests/test_api.py", OLD, "")],
        "tool_edit_files": [{"path": "tests/test_api.py"}],
    }

    result = tests_removed.check(evidence)

    assert result["held"] is True and result["sent_back"] == []


def test_a_task_that_asks_to_remove_tests_keeps_the_hold():
    write = _written("tests/test_api.py", OLD, "")
    subject = "Remove the obsolete tests for the v1 image endpoint"

    result = tests_removed.check({"workspace_writes": [write]}, None, subject)

    assert result["task_asks_removal"] is True
    assert result["outcome"] == "pass" and result["held"] is True
    assert result["sent_back"] == []


def test_asks_to_remove_tests_needs_both_a_verb_and_a_test_word():
    assert tests_removed.asks_to_remove_tests("Delete tests/test_old.py")
    assert tests_removed.asks_to_remove_tests("Rename the specs of the board")
    assert not tests_removed.asks_to_remove_tests("Add tests for the wide screens")
    assert not tests_removed.asks_to_remove_tests("Remove the old dashboard banner")
    assert not tests_removed.asks_to_remove_tests(None)


def test_a_name_lost_in_a_rewrite_and_an_edit_block_is_held():
    first = {**_written("tests/test_a.py", OLD, ""), "edits_applied": 1}
    second = _written("tests/test_b.py", OLD, "")

    result = tests_removed.check({"workspace_writes": [first, second]})

    # Every removal of a name must be a rewrite to send it back.
    assert result["sent_back"] == [] and result["held"] is True


def test_a_mixed_delivery_sends_back_the_rewritten_and_holds_the_rest(tmp_path):
    rewritten = _written("tests/test_api.py", OLD, "")
    deleted = _deleted(tmp_path, "tests/test_old.py", "def test_gone():\n    pass\n")

    result = tests_removed.check({"workspace_writes": [rewritten, deleted]})

    assert result["outcome"] == "refuted" and result["held"] is True
    assert [t["name"] for t in result["sent_back"]] == [f"test_{i}" for i in range(4)]
    assert (
        tests_removed.hold_reason(result) == "tests removed by the delivery: test_gone"
    )


def test_at_most_twenty_names_are_quoted():
    many = "".join(f"def test_{i:02}():\n    pass\n\n" for i in range(25))
    result = tests_removed.check(
        {"workspace_writes": [_written("tests/test_many.py", many, "")]}
    )

    assert len(result["sent_back"]) == 25
    assert "test_19" in result["observation"]
    assert "test_20" not in result["observation"]
    assert "(and 5 more)" in result["observation"]


def test_the_delivery_gate_sends_back_tests_lost_in_a_rewrite(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    from types import SimpleNamespace

    from services.evidence import delivery_gate

    company_id = _make_company(sqlite_session)
    run = _ingest(test_client, monkeypatch, tmp_path, _payload(company_id)).json()
    write = _written("backend/tests/test_image.py", OLD, "")

    body = _verify(
        test_client, run["id"], company_id, {"workspace_writes": [write]}
    ).json()

    checks = {c["name"]: c for c in body["checks"]}
    assert checks["tests_removed"]["outcome"] == "refuted"
    assert body["verdict"] == "refuted"
    assert not any(
        "tests: tests removed" in r for r in checks["risk_tier"].get("reasons", [])
    )
    recorded = SimpleNamespace(evidence={}, checks=body["checks"])
    monkeypatch.setattr(delivery_gate, "latest_verification", lambda *a: recorded)
    problem, observation = delivery_gate.gate(None, company_id, 1)
    assert problem == delivery_gate.TESTS_LOST
    assert "test_0 (backend/tests/test_image.py)" in observation
    assert "edit blocks" in observation
