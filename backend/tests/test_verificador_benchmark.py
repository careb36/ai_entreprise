"""The verifier benchmark, as a gate.

``bench/verifier/`` measures the product's central claim: of the deliveries
whose claims the evidence contradicts or cannot support, how many does the
verifier refuse to believe. Run by hand it prints a table; here it runs in the
suite, so a regression in ``services/evidence/verification.py`` fails CI instead
of quietly changing the number. ``conftest.py`` puts ``bench/`` on ``sys.path``.

Beside it, the checks that had nothing to compare (policy ``v6``): each says so,
and that changes no verdict.
"""

from services.contracts import verdict_gaps
from services.evidence import (
    company_standards_verdict,
    criteria_tests,
    doc_links,
    evidence_origin,
    protected_check,
    verdict_basis,
)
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
