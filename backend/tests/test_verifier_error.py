"""A Verifier that raises fails closed, and a send-back quotes logged errors.

Sprint 6, task 23 (issue #782): a check looked up ``BacklogItem.external_ref``,
which does not exist. The worker logged the error and recorded no
verification, so the delivery gate, finding none, would let a delivery
through; in the task's own tests the cause showed only as
``'NoneType' object has no attribute 'checks'``, and the Developer spent its
reworks on the symptom.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from models import Company
from models.agent_run import AgentRun
from services.evidence import agent_run_service, criteria_tests, delivery_gate
from services.evidence.verification import check_tests_run
from services.loop import platform_hold
from services.loop.worker import record

LOGGED = (
    "FAILED tests/test_acceptance.py::test_x - AttributeError: 'NoneType' object"
    " has no attribute 'checks'\n"
    "------------------------------ Captured log call ------------------------------\n"
    "WARNING  fabrique-backend:audit_signing.py:81 AUDIT_SIGNING_KEY is not "
    "configured.\n"
    "WARNING  fabrique-task-worker:record.py:161 AgentRun recording failed for "
    "item=1: AttributeError: external_ref\n"
    "ERROR    fabrique-task-worker:record.py:161 AgentRun recording failed for "
    "item=1: AttributeError: external_ref\n"
    "=========================== short test summary info ============================\n"
    "FAILED tests/test_acceptance.py::test_x - AttributeError: 'NoneType' object"
    " has no attribute 'checks'\n"
    "1 failed, 10 passed in 1.2s\n"
)


def test_a_send_back_quotes_the_errors_the_tests_logged():
    evidence = {"test_run": {"command": "pytest -q", "exit_code": 1}}
    criteria_tests.record_results(evidence, LOGGED)
    assert evidence["test_run"]["logged_errors"] == [
        "AgentRun recording failed for item=1: AttributeError: external_ref"
    ]
    observation = check_tests_run(evidence)["observation"]
    assert (
        "the tests logged: AgentRun recording failed for item=1: "
        "AttributeError: external_ref" in observation
    )
    assert "AUDIT_SIGNING_KEY" not in observation


def _run(session, item_id):
    company = Company(company_name=f"Verr {uuid4().hex[:6]}")
    session.add(company)
    session.commit()
    run = AgentRun(
        company_id=company.id,
        external_ref=f"task-{item_id}",
        version=1,
        producer="le-fabrique-task-worker",
        artifact_text="x",
        artifact_digest="d",
        artifact_size=1,
        finished_at=datetime.now(UTC),
    )
    session.add(run)
    session.commit()
    return run


def test_a_verifier_that_raises_is_recorded_and_the_gate_holds_it(
    sqlite_session, monkeypatch
):
    engine = sqlite_session.get_bind()
    monkeypatch.setattr(record, "engine", engine)
    item_id = int(uuid4().int % 100000)
    run = _run(sqlite_session, item_id)
    assert record._verifier_failed(run.id, {"k": 1}, AttributeError("external_ref"))
    problem, observation = delivery_gate.gate(engine, run.company_id, item_id)
    assert problem == delivery_gate.VERIFIER_FAILED
    assert platform_hold.is_platform_problem(problem)
    assert "AttributeError: external_ref" in observation
    sqlite_session.refresh(run)
    assert run.status == "unverifiable"
    check = delivery_gate.latest_verification(engine, run.company_id, item_id).checks[0]
    assert check["cause"] == agent_run_service.VERIFIER_ERROR


def test_without_a_run_there_is_nothing_to_record():
    assert record._verifier_failed(None, {}, RuntimeError("x")) is None
