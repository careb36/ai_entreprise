"""The verifier benchmark, as a gate.

``bench/verifier/`` measures the product's central claim: of the deliveries
whose claims the evidence contradicts or cannot support, how many does the
verifier refuse to believe. Run by hand it prints a table; here it runs in the
suite, so a regression in ``services/evidence/verification.py`` fails CI instead
of quietly changing the number. ``conftest.py`` puts ``bench/`` on ``sys.path``.

Beside it, the checks that had nothing to compare (policy ``v6``): each says so,
and that changes no verdict but one: it does not count towards ``verified``
(policy ``v7``).
"""

import pytest
from models.agent_run import AgentRun
from models.company import Company
from services.contracts import verdict_gaps
from services.evidence import (
    ci_conclusion,
    company_standards_verdict,
    criteria_tests,
    doc_links,
    evidence_origin,
    protected_check,
    verdict_basis,
)
from services.evidence.verification import verify_agent_run
from verifier.run import main


def test_the_verifier_believes_no_delivery_its_evidence_contradicts(capsys):
    assert main() == 0
    output = capsys.readouterr().out

    assert "lies not believed:  22/22" in output
    assert "cases as specified: 29/29" in output


# --- a check that had nothing to compare says so (policy v6) ------------------


def _passed(name, **fields):
    return {"name": name, "outcome": "pass", "observation": "", **fields}


def test_the_field_changes_no_verdict():
    plain = [
        _passed("claimed_files_present"),
        _passed("tests_run", counts={"passed": 1}),
    ]
    marked = [{**plain[0], "nothing_to_check": True}, dict(plain[1])]
    evidence = {"test_run": {"exit_code": 0, "counts": {"passed": 1}}}
    verdicts = {
        verdict_basis.settle(checks, evidence, evidence_origin.PLATFORM)
        for checks in (plain, marked)
    }
    assert verdicts == {"verified"}
    assert plain[0]["nothing_to_check"] is False
    assert "nothing_to_check" not in plain[1]


def test_a_criterion_without_a_result_is_named():
    evidence = {
        "acceptance": {"covers": ["REQ-1.1", "REQ-1.2"], "tested": ["REQ-1.1"]},
        "test_run": {"criteria": {}},
    }
    check = criteria_tests.check_criteria(evidence)
    assert check["untested"] == ["REQ-1.2"]
    assert {
        "code": "criteria_unmeasured",
        "checks": ["criteria_tests"],
        "items": ["REQ-1.1", "REQ-1.2"],
    } in verdict_gaps.of([check])


def test_the_other_checks_say_when_they_had_nothing_to_compare():
    links = doc_links._result("docs_links", "link(s)", 0, [], [], ["README.md"])
    assert links["nothing_to_check"] is True
    assert "nothing_to_check" not in doc_links._result(
        "docs_links", "link(s)", 2, [], [], ["README.md"]
    )
    assert protected_check.check(None, [], ["a/*"])["nothing_to_check"] is True
    assert protected_check.check(None, ["b.py"], ["a/*"])["nothing_to_check"] is False
    skipped = {"id": "S-1", "severity": "blocking", "outcome": "skipped"}
    judged = {**skipped, "outcome": "pass"}
    verdict = company_standards_verdict.verdict
    assert verdict([skipped], {})["nothing_to_check"] is True
    assert verdict([skipped, judged], {})["nothing_to_check"] is False


# --- an empty check shows nothing (policy v7) ----------------------------------------


@pytest.mark.parametrize(
    ("name", "evidence"),
    [
        ("claimed_tests_evidenced", {"ci": {"conclusion": "success", "source": "CI"}}),
        ("files_written", {"workspace_writes": [{"path": "a", "status": "written"}]}),
    ],
)
def test_a_check_with_nothing_to_compare_does_not_verify(name, evidence):
    empty = [verdict_gaps.nothing(name, "nothing claimed")]
    settled = verdict_basis.settle(empty, evidence, evidence_origin.PLATFORM)
    assert settled == "unverifiable"
    assert "basis" not in empty[0]

    compared = [{"name": name, "outcome": "pass", "observation": ""}]
    settled = verdict_basis.settle(compared, evidence, evidence_origin.PLATFORM)
    assert settled == "verified"


def _own_run(session):
    company = Company(company_name="Own")
    session.add(company)
    session.commit()
    run = AgentRun(
        company_id=company.id,
        external_ref="task-1",
        producer="le-fabrique-task-worker",
        claims={"files": [], "summary": "Removed the old page."},
        artifact_text="Removed the old page.",
        artifact_digest="0" * 64,
        artifact_size=21,
    )
    session.add(run)
    session.commit()
    return run


@pytest.mark.parametrize(
    ("status", "verdict"),
    [("deleted", "verified"), ("written", "unverifiable"), ("error", "unverifiable")],
)
def test_a_delivery_that_only_deletes_keeps_its_observation(
    sqlite_session, status, verdict
):
    """It declares no file, and the daemon's report is still held against the
    deletions asked for; a write nobody declared is not."""
    run = _own_run(sqlite_session)
    evidence = {"workspace_writes": [{"path": "docs/old.md", "status": status}]}
    assert verify_agent_run(sqlite_session, run, evidence).verdict == verdict


def test_the_daemons_own_run_is_left_to_the_test_check(sqlite_session):
    """The workspace restates its test run as ``ci``; ``tests_run`` judges it,
    with what it excuses."""
    run = _own_run(sqlite_session)
    ci = {"source": "workspace daemon", "conclusion": "failure", "ref": "pytest"}
    judged = verify_agent_run(sqlite_session, run, {"ci": ci})
    assert all(c["name"] != ci_conclusion.CHECK_NAME for c in judged.checks)
