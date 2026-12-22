"""What a verification leaves behind: a re-verification appends to the history
(oldest first) and never rewrites an earlier row, no model is called, one
linked audit row is written and the run's status updated, and another
company's run is a 404 that writes nothing. A check records whether it had
anything to compare, and the verdict is served with what it did not check. The shared rows are in
``verification_helpers``.
"""

import pytest
from models.agent_run import AgentRun, Verification
from models.audit import AuditLog
from services.contracts import verdict_gaps
from sqlmodel import select
from verification_helpers import _ingest, _make_company, _payload, _verify


def test_reverification_appends_history_and_returns_oldest_first(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    run = _ingest(
        test_client,
        monkeypatch,
        tmp_path,
        _payload(company_id, claims={"summary": "75 tests passed"}),
    ).json()

    first_response = _verify(test_client, run["id"], company_id)
    first_id = first_response.json()["id"]
    first_before = sqlite_session.get(Verification, first_id)
    first_columns = {
        column.name: getattr(first_before, column.name)
        for column in Verification.__table__.columns
    }
    second_response = _verify(
        test_client,
        run["id"],
        company_id,
        {
            "ci": {
                "conclusion": "success",
                "source": "github-check-run",
                "ref": "run/125",
            }
        },
    )
    history_response = test_client.get(
        f"/v1/agent_runs/{run['id']}/verifications",
        params={"company_id": company_id},
    )
    verification_audits = [
        audit
        for audit in sqlite_session.exec(
            select(AuditLog).where(AuditLog.action == "agent_run_verified")
        ).all()
        if audit.details.get("company_id") == str(company_id)
    ]

    assert first_response.json()["verdict"] == "unverifiable"
    # A caller's CI conclusion supports the claim and does not verify the run.
    assert second_response.json()["verdict"] == "unverifiable"
    assert len(verification_audits) == 2
    assert sqlite_session.get(Verification, second_response.json()["id"]).evidence == {
        # What the caller sent, apart from the platform's own keys (issue #957).
        "supplied": {
            "ci": {
                "conclusion": "success",
                "source": "github-check-run",
                "ref": "run/125",
            }
        },
        # The policy the verdict was computed under (issue #766).
        "verdict_policy": {"version": "v6", "required": []},
    }
    assert {
        column.name: getattr(sqlite_session.get(Verification, first_id), column.name)
        for column in Verification.__table__.columns
    } == first_columns
    assert [item["id"] for item in history_response.json()["verifications"]] == [
        first_id,
        second_response.json()["id"],
    ]


def test_verification_does_not_call_llm(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    import llm_proxy_client

    company_id = _make_company(sqlite_session)
    run = _ingest(
        test_client,
        monkeypatch,
        tmp_path,
        _payload(company_id, claims={"summary": "backend/app/crypto.py"}),
    ).json()

    def unexpected_llm_call(*args, **kwargs):
        raise AssertionError("LLM must not be called")

    monkeypatch.setattr(llm_proxy_client.LLMProxyClient, "chat", unexpected_llm_call)
    monkeypatch.setattr(
        llm_proxy_client.LLMProxyClient, "chat_async", unexpected_llm_call
    )
    response = _verify(test_client, run["id"], company_id)

    assert response.status_code == 201


def test_verification_writes_one_linked_audit_and_updates_run_status(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    run = _ingest(
        test_client,
        monkeypatch,
        tmp_path,
        _payload(company_id, claims={"summary": "backend/app/crypto.py"}),
    ).json()

    response = _verify(test_client, run["id"], company_id)
    verification = sqlite_session.get(Verification, response.json()["id"])
    audits = [
        audit
        for audit in sqlite_session.exec(
            select(AuditLog).where(AuditLog.action == "agent_run_verified")
        ).all()
        if audit.details.get("company_id") == str(company_id)
    ]
    stored_run = sqlite_session.get(AgentRun, run["id"])
    assert response.status_code == 201
    assert len(audits) == 1
    assert audits[0].details["company_id"] == str(company_id)
    assert verification.audit_log_id == audits[0].id
    assert stored_run.status == response.json()["verdict"]


def test_cross_tenant_verification_returns_404_without_writes(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_a = _make_company(sqlite_session, name="Company A")
    company_b = _make_company(sqlite_session, name="Company B")
    run = _ingest(
        test_client,
        monkeypatch,
        tmp_path,
        _payload(company_b, claims={"summary": "work"}),
    ).json()

    response = _verify(test_client, run["id"], company_a)

    assert response.status_code == 404
    assert (
        sqlite_session.exec(
            select(Verification).where(Verification.agent_run_id == run["id"])
        ).all()
        == []
    )
    assert [
        audit
        for audit in sqlite_session.exec(
            select(AuditLog).where(AuditLog.action == "agent_run_verified")
        ).all()
        if audit.details.get("company_id") == str(company_a)
    ] == []


# --- what a verdict did not check (issue #997) ---------------------------------


def _check(name, outcome="pass", **fields):
    return {"name": name, "outcome": outcome, "observation": "", **fields}


def _said(checks):
    return {gap["code"]: gap["checks"] for gap in verdict_gaps.of(checks)}


# A delivery with nothing left unsaid: it claimed, the platform read it back,
# its tests ran isolated and noticed the faults planted.
WHOLE = [
    _check("artifact_nonempty", nothing_to_check=False),
    _check("claimed_files_present", nothing_to_check=False),
    _check("claimed_tests_evidenced", nothing_to_check=False, basis="observation"),
    _check("files_written", nothing_to_check=False, basis="observation"),
    _check("tests_run", counts={"passed": 3}, basis="observation"),
    _check("sandbox", isolated=True),
    _check("planted_faults", planted=3, noticed=3),
    _check("risk_tier", tier="low"),
]


def _with(*changed, without=()):
    names = {c["name"] for c in changed} | set(without)
    return [c for c in WHOLE if c["name"] not in names] + list(changed)


def test_a_run_with_nothing_claimed_says_so_and_keeps_its_verdict(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    run = _ingest(
        test_client, monkeypatch, tmp_path, _payload(company_id, claims={})
    ).json()

    body = _verify(test_client, run["id"], company_id).json()
    empty = {c["name"]: c.get("nothing_to_check") for c in body["checks"]}
    served = test_client.get(
        f"/v1/agent_runs/{run['id']}/verifications", params={"company_id": company_id}
    ).json()["verifications"][0]

    assert body["verdict"] == "unverifiable"
    assert {c["outcome"] for c in body["checks"][:3]} == {"pass"}
    assert empty["artifact_nonempty"] is False
    assert empty["claimed_files_present"] is True
    assert empty["claimed_tests_evidenced"] is True
    assert body["rests_on"] == []
    assert body["not_checked"] == [
        {"code": "nothing_observed", "checks": ["observed_by_platform"]},
        {
            "code": "nothing_claimed",
            "checks": ["claimed_files_present", "claimed_tests_evidenced"],
        },
    ]
    assert served["not_checked"] == body["not_checked"]
    # Computed from the recorded checks, never stored beside them.
    stored = sqlite_session.get(Verification, body["id"])
    assert verdict_gaps.of(stored.checks) == body["not_checked"]


def test_a_whole_record_leaves_nothing_unsaid():
    assert verdict_gaps.of(WHOLE) == []
    assert verdict_gaps.rests_on(WHOLE) == [
        "claimed_tests_evidenced",
        "files_written",
        "tests_run",
    ]


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        ([], {"no_checks_recorded": []}),
        (
            [_check("verification", "unverifiable", cause="verifier_error")],
            {"verifier_error": ["verification"]},
        ),
        (
            _with(_check("tests_run", "unverifiable")),
            {"no_tests_run": ["tests_run"]},
        ),
        (
            _with(_check("tests_run", counts={"passed": 0, "skipped": 2})),
            {"no_test_passed": ["tests_run"]},
        ),
        (
            _with(_check("tests_run", counts=None)),
            {"tests_uncounted": ["tests_run"]},
        ),
        (
            _with(_check("sandbox", isolated=False)),
            {"ran_unisolated": ["sandbox"]},
        ),
        (
            _with(_check("application_started", sandbox={"mode": "host"})),
            {"ran_unisolated": ["application_started"]},
        ),
        (_with(without=["sandbox"]), {"isolation_unknown": []}),
        (
            _with(_check("e2e_run", "unverifiable")),
            {"unverifiable_checks": ["e2e_run"]},
        ),
        (
            _with(verdict_gaps.nothing("claimed_tests_evidenced", "")),
            {"nothing_to_check_for": ["claimed_tests_evidenced"]},
        ),
        (_with(without=["planted_faults"]), {"faults_not_planted": []}),
        (
            _with(_check("planted_faults", planted=0)),
            {"faults_not_planted": ["planted_faults"]},
        ),
        # An older record: the check's basis does not say there was a claim.
        (
            _with(
                _check("claimed_files_present"),
                _check("claimed_tests_evidenced", basis="observation"),
            ),
            {
                "emptiness_not_recorded": [
                    "claimed_files_present",
                    "claimed_tests_evidenced",
                ]
            },
        ),
        # A refuted check was held against something, whatever the record says.
        (_with(_check("files_written", "refuted")), {}),
    ],
)
def test_each_gap_is_read_from_the_recorded_checks(checks, expected):
    assert _said(checks) == expected
    assert set(expected) <= set(verdict_gaps.CODES)


def test_a_verdict_never_rests_on_an_empty_check_or_one_that_does_not_say():
    checks = _with(
        {
            **verdict_gaps.nothing("claimed_tests_evidenced", ""),
            "basis": "observation",
        },
        _check("files_written", basis="observation"),
    )
    assert verdict_gaps.rests_on(checks) == ["tests_run"]


def test_a_text_that_lists_outcomes_never_calls_an_empty_check_a_pass():
    assert verdict_gaps.outcome_word(verdict_gaps.nothing("a", "")) == (
        "nothing to check"
    )
    assert verdict_gaps.outcome_word(_check("a", nothing_to_check=False)) == "pass"
    assert verdict_gaps.outcome_word(_check("a")) == "pass"
