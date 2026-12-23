"""The gate a delivery passes before QA sees it, read from the Verifier's record.

``gate`` says why the task's latest delivery must not reach QA (a refuted
or unconfirmed delivery, failed tests, a failed or edited acceptance test, a
violated standard), or that it is queued for an offline daemon; ``risk`` is
the Verifier's risk tier on it; ``latest_verification`` is the record both
read. Everything here is an observation the Verifier made, never the agent's
word.
"""

from __future__ import annotations

from typing import Any

from models.agent_run import AgentRun, Verification
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from services.contracts import text_codes
from services.contracts.verdicts import VERDICT_REFUTED, VERDICT_UNVERIFIABLE
from services.evidence import (
    agent_run_service,
    app_check,
    changelog_diff,
    command_runs,
    company_standards_check,
    criteria_tests,
    doc_build,
    doc_links,
    metric_matches,
    security_probe,
    standards,
    test_collection,
    tests_removed,
)

_TASK_WORKER = "le-fabrique-task-worker"
DELIVERY_QUEUED = "delivery queued"
TESTS_LOST = "tests lost in a whole-file rewrite"
COMPANY_STANDARD_VIOLATED = "company standard violated"


# The checks whose refutation sends a delivery back, and the problem named.
_GATE_PROBLEMS = {
    "files_written": "delivery refuted",
    "tests_run": "tests failed",
    criteria_tests.CHECK_CRITERIA: "acceptance tests failed",
    criteria_tests.CHECK_UNTOUCHED: "acceptance test edited",
    standards.CHECK_NAME: "standards violated",
    # A blocking company standard failed (issue #700): the failing ids.
    company_standards_check.CHECK_NAME: COMPANY_STANDARD_VIOLATED,
    "secops": "security scan failed",
    "grounded": "invented dependency or import",
    app_check.CHECK_INSTALL: "dependency install failed",
    app_check.CHECK_APP: "application failed to start",
    app_check.CHECK_E2E: "end-to-end tests failed",
    security_probe.CHECK_NAME: "security probe refuted",
    command_runs.CHECK_NAME: "required command failed",
    doc_links.CHECK_LINKS: "broken documentation links",
    doc_links.CHECK_CODE_PATHS: "documentation cites missing paths",
    doc_build.CHECK_NAME: "documentation build failed",
    changelog_diff.CHECK_NAME: "changelog claims what the diff does not show",
    metric_matches.CHECK_MATCHES: "claimed metric refuted by the observed one",
    metric_matches.CHECK_THRESHOLD: "metric outside its declared threshold",
    # Tests lost only to a whole-file rewrite the task did not ask for (#782).
    tests_removed.CHECK_NAME: TESTS_LOST,
}

# The test command found no tests (``test_collection``): the company's
# configuration, not the delivery. The loop holds the task for a person and
# spends no rework on it (``services/loop/platform_hold.py``).
TESTS_NOT_FOUND = "test command found no tests"
# The Verifier itself raised (``agent_run_service.record_verification_failure``):
# the platform's bug, held for a person with no rework spent.
VERIFIER_FAILED = "the verifier failed"
PLATFORM_PROBLEMS = frozenset({TESTS_NOT_FOUND, VERIFIER_FAILED})

# The problems the code itself caused: the Developer fixes the code.
CODE_PROBLEMS = frozenset(
    {
        "tests failed",
        "dependency install failed",
        "application failed to start",
        "end-to-end tests failed",
        "invented dependency or import",
        "security probe refuted",
        "required command failed",
        "metric outside its declared threshold",
        COMPANY_STANDARD_VIOLATED,
    }
)


def gate(engine: Engine, company_id: int, item_id: int) -> tuple[str, str] | None:
    """
    ``(problem, observation)`` when the task's latest delivery must not reach QA.

    Gates on a refuted delivery (files missing, rejected or different on disk),
    an unconfirmed one (daemon silent) and, when delivery tests are enabled, a
    test run that failed.  A delivery queued for an offline daemon returns
    ``DELIVERY_QUEUED``: the task waits, neither reviewed nor reworked, until
    the daemon reports what it wrote.  A test run that found no tests returns
    ``TESTS_NOT_FOUND`` first, a platform problem (``PLATFORM_PROBLEMS``) the
    loop holds for a person.  Other checks — an unevidenced "tests pass" claim, a
    test run that could not happen — are left to the evidence page, so an
    honest claim never forces a rework.

    Scoped to the task's company: ``POST /v1/agent_runs`` lets any company
    ingest a run with any producer and reference, so a run is only trusted
    when it belongs to the same company as the task.
    """
    verification = latest_verification(engine, company_id, item_id)
    if verification is None:
        return None
    if (verification.evidence or {}).get("delivery_queued"):
        return DELIVERY_QUEUED, (verification.evidence or {}).get("reason") or ""
    checks = list(verification.checks or [])
    for check in checks:
        if check.get("cause") == agent_run_service.VERIFIER_ERROR:
            return VERIFIER_FAILED, _observed(check)
        # Before any other reason: no rework helps while no test can run.
        if (
            check.get("name") == "tests_run"
            and check.get("cause") == test_collection.CAUSE
        ):
            return TESTS_NOT_FOUND, _observed(check)
    # An edited acceptance test is the reason to give first: the tests that
    # then fail are QA's, restored.
    checks.sort(key=lambda c: c.get("name") != criteria_tests.CHECK_UNTOUCHED)
    for check in checks:
        name, outcome = check.get("name"), check.get("outcome")
        if name == "files_written" and outcome == VERDICT_UNVERIFIABLE:
            return "delivery unconfirmed", _observed(check)
        if outcome == VERDICT_REFUTED and name in _GATE_PROBLEMS:
            return _GATE_PROBLEMS[name], _observed(check)
    return None


def _observed(check: dict[str, Any]) -> str:
    """The check's observation, with the code its record holds."""
    return text_codes.restored(check, "observation")


def risk(engine: Engine, company_id: int, item_id: int) -> dict[str, Any] | None:
    """The Verifier's ``risk_tier`` check on the task's latest delivery, if any."""
    verification = latest_verification(engine, company_id, item_id)
    if verification is None:
        return None
    for check in verification.checks or []:
        if check.get("name") == "risk_tier":
            return check
    return None


def latest_verification(
    engine: Engine, company_id: int, item_id: int
) -> Verification | None:
    """The latest verification of the task worker's run for this task, in its company."""
    with Session(engine) as session:
        run = session.exec(
            select(AgentRun)
            .where(
                AgentRun.company_id == company_id,
                AgentRun.external_ref == f"task-{item_id}",
                AgentRun.producer == _TASK_WORKER,
            )
            .order_by(AgentRun.version.desc())
        ).first()
        if run is None:
            return None
        verification = session.exec(
            select(Verification)
            .where(Verification.agent_run_id == run.id)
            .order_by(Verification.id.desc())
        ).first()
    return verification
