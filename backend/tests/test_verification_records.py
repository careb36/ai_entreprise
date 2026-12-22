"""What a verification leaves behind: a re-verification appends to the history
(oldest first) and never rewrites an earlier row, no model is called, one
linked audit row is written and the run's status updated, and another
company's run is a 404 that writes nothing. Each verification and its audit
row say who supplied the evidence (issue #957). The shared rows are in
``verification_helpers``.
"""

import secrets

import auth_tokens
import pytest
from config import settings
from models import CompanyMember, User
from models.agent_run import IN_HOUSE_PRODUCERS, AgentRun, Verification
from models.audit import AuditLog
from services.evidence.review_changes import run_changes
from services.evidence.verification import verify_agent_run
from services.platform import api_tokens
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
        "verdict_policy": {"version": "v3", "required": []},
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


# --- who supplied the evidence (issue #957) -----------------------------------

# What the platform's own evidence of a delivery looks like, sent by a caller.
_WRITE = {"path": "app/api.py", "status": "written", "sha256": "a" * 64}
_REPORT = {
    "workspace_root": "/srv/project",
    "workspace_writes": [_WRITE],
    "expected": {"app/api.py": "a" * 64},
    "test_run": {
        "command": "pytest",
        "exit_code": 0,
        "output_tail": "3 passed",
        "full_log": {"observed": False, "reason": "full logs are turned off"},
    },
    "snapshot": {"id": "s1", "files": []},
}
_DIFF = "diff --git a/app/api.py b/app/api.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n"


def _external(client, monkeypatch, tmp_path, company_id):
    claims = {"summary": "changed app/api.py", "files": ["app/api.py"]}
    payload = _payload(company_id, artifact=_DIFF, claims=claims)
    return _ingest(client, monkeypatch, tmp_path, payload).json()


def _audit_origin(session, verification_id):
    row = session.get(Verification, verification_id)
    return session.get(AuditLog, row.audit_log_id).details["evidence_origin"]


@pytest.fixture
def callers(sqlite_session, monkeypatch):
    """A Manager and an API token of one company, with authentication on."""
    key = secrets.token_urlsafe(48)
    monkeypatch.setattr(auth_tokens, "_configured_key", lambda: key)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    company_id = _make_company(sqlite_session, "Origins")
    user = User(
        email=f"m-{secrets.token_hex(6)}@example.com", full_name="M", password_hash="x"
    )
    sqlite_session.add(user)
    sqlite_session.commit()
    sqlite_session.add(
        CompanyMember(company_id=company_id, user_id=user.id, human_role="Manager")
    )
    sqlite_session.commit()
    session_token = auth_tokens.create_access_token(user_id=user.id, email=user.email)
    token, raw = api_tokens.create_token(
        sqlite_session, company_id, "ci", role="Manager", created_by_user_id=user.id
    )
    return {
        "company_id": company_id,
        "user": (user.id, session_token),
        "api_token": (token.id, raw),
    }


@pytest.mark.parametrize("kind", ["user", "api_token"])
def test_the_origin_is_the_authenticated_caller_whatever_the_body_says(
    sqlite_session, test_client, monkeypatch, tmp_path, callers, kind
):
    company_id = callers["company_id"]
    number, bearer = callers[kind]
    headers = {"Authorization": f"Bearer {bearer}"}
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path))
    claims = {"summary": "changed app/api.py", "files": ["app/api.py"]}
    run = test_client.post(
        "/v1/agent_runs",
        headers=headers,
        json=_payload(company_id, artifact=_DIFF, claims=claims),
    ).json()
    response = test_client.post(
        f"/v1/agent_runs/{run['id']}/verify",
        headers=headers,
        json={
            "company_id": company_id,
            "evidence": {**_REPORT, "evidence_origin": {"kind": "platform"}},
            "evidence_origin": {"kind": "platform"},
        },
    )
    body = response.json()
    origin = {"kind": kind, "id": number, "supplied": True}
    assert body["evidence_origin"] == origin
    assert _audit_origin(sqlite_session, body["id"]) == origin
    # All of it passes, and none of it is the platform's observation.
    checks = {c["name"]: c for c in body["checks"]}
    assert body["verdict"] == "unverifiable"
    assert {c["outcome"] for n, c in checks.items() if n != "observed_by_platform"} == {
        "pass"
    }
    assert (
        checks["tests_run"]["basis"] == checks["files_written"]["basis"] == "supplied"
    )
    words = {"user": f"user #{number}", "api_token": f"API token #{number}"}[kind]
    assert words in checks["observed_by_platform"]["observation"]


def test_supplied_evidence_never_reads_as_the_daemons_report(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    run = _external(test_client, monkeypatch, tmp_path, company_id)
    body = _verify(test_client, run["id"], company_id, _REPORT).json()

    assert set(body["evidence"]) == {"supplied", "verdict_policy"}
    assert body["evidence"]["supplied"] == _REPORT
    params = {"company_id": company_id}
    changes = test_client.get(f"/v1/agent_runs/{run['id']}/changes", params=params)
    assert changes.json()["source"] == "artifact"
    assert changes.json()["snapshot"] is None
    logs = test_client.get(f"/v1/agent_runs/{run['id']}/logs", params=params)
    assert logs.json() == {"logs": []}


def test_supplied_evidence_still_refutes(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    run = _external(test_client, monkeypatch, tmp_path, company_id)
    failed = _REPORT | {"test_run": {"command": "pytest", "exit_code": 1}}
    body = _verify(test_client, run["id"], company_id, failed).json()
    assert body["verdict"] == "refuted"
    tests_run = next(c for c in body["checks"] if c["name"] == "tests_run")
    assert tests_run["basis"] == "supplied"
    assert "observed_by_platform" not in [c["name"] for c in body["checks"]]


def test_a_request_without_evidence_records_who_asked(
    sqlite_session, test_client, monkeypatch, tmp_path
):
    company_id = _make_company(sqlite_session)
    run = _external(test_client, monkeypatch, tmp_path, company_id)
    body = _verify(test_client, run["id"], company_id).json()
    assert body["evidence_origin"] == {
        "kind": "anonymous",
        "id": None,
        "supplied": False,
    }
    assert "supplied" not in body["evidence"]


@pytest.mark.parametrize("producer", IN_HOUSE_PRODUCERS)
def test_the_factorys_own_runs_take_no_evidence_from_a_caller(
    sqlite_session, test_client, monkeypatch, tmp_path, producer
):
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path))
    company_id = _make_company(sqlite_session)
    run = AgentRun(
        company_id=company_id,
        external_ref="task-1",
        producer=producer,
        claims={"summary": "changed app/api.py", "files": ["app/api.py"]},
        artifact_text="app/api.py",
        artifact_digest="d",
        artifact_size=10,
    )
    sqlite_session.add(run)
    sqlite_session.commit()
    for evidence in (None, _REPORT):
        response = _verify(test_client, run.id, company_id, evidence)
        assert response.status_code == 409
        assert "the factory's own" in response.json()["detail"]
    rows = select(Verification).where(Verification.agent_run_id == run.id)
    assert sqlite_session.exec(rows).all() == []
    # The platform's own path verifies it, and its evidence reads as before.
    verification = verify_agent_run(sqlite_session, run, _REPORT)
    assert verification.verdict == "verified"
    assert verification.evidence_origin == {"kind": "platform"}
    assert _audit_origin(sqlite_session, verification.id) == {"kind": "platform"}
    assert run_changes(sqlite_session, run)["source"] == "workspace"


@pytest.mark.parametrize(
    "name", [*IN_HOUSE_PRODUCERS, " le-fabrique-task-worker ", "Le-Fabrique-Graph"]
)
def test_an_in_house_producer_name_is_refused_on_ingestion(
    sqlite_session, test_client, monkeypatch, tmp_path, name
):
    company_id = _make_company(sqlite_session)
    payload = _payload(company_id, producer=name)
    response = _ingest(test_client, monkeypatch, tmp_path, payload)
    assert response.status_code == 422
    assert "reserved" in response.json()["detail"]
    rows = select(AgentRun).where(AgentRun.company_id == company_id)
    assert sqlite_session.exec(rows).all() == []


def test_a_row_from_before_the_origin_stays_unknown(sqlite_session, test_client):
    """Not filled in as the platform's, and its verdict is not rewritten."""
    company_id = _make_company(sqlite_session)
    sources = {}
    for producer in ("copilot", "le-fabrique-task-worker"):
        run = AgentRun(
            company_id=company_id,
            external_ref=f"old:{producer}",
            producer=producer,
            artifact_text=_DIFF,
            artifact_digest="d",
            artifact_size=len(_DIFF),
            status="verified",
        )
        sqlite_session.add(run)
        sqlite_session.commit()
        sqlite_session.add(
            Verification(
                company_id=company_id,
                agent_run_id=run.id,
                verdict="verified",
                checks=[],
                evidence=_REPORT,
            )
        )
        sqlite_session.commit()
        [row] = test_client.get(
            f"/v1/agent_runs/{run.id}/verifications", params={"company_id": company_id}
        ).json()["verifications"]
        assert (row["verdict"], row["evidence_origin"]) == ("verified", None)
        sources[producer] = run_changes(sqlite_session, run)["source"]
    # Only the loop ever verified the factory's runs, so those still read as
    # the daemon's report; another producer's do not.
    assert sources == {"copilot": "artifact", "le-fabrique-task-worker": "workspace"}
