"""A required check that did not run is unverifiable, never a silent pass (issue #766).

On 2026-11-20 the factory's company held 66 verifications and none contained
a test run: with tests off nothing was recorded, the Verifier added
``tests_run`` only when ``test_run`` was present, and the verdict looked only
at the checks present. ``services/evidence/required_checks.py`` decides what a
delivery must show from the paths it changes, ``verdict_basis`` that at least
one check rests on an observation, and ``diff_paths`` reads the paths of a
diff the producer sent (issue #957). Each verification and its audit row say
who supplied the evidence, and a caller's never verifies a run.
"""

from __future__ import annotations

import secrets
from uuid import uuid4

import auth_tokens
import pytest
from config import settings
from models import Company, CompanyMember, User
from models.agent_run import IN_HOUSE_PRODUCERS, AgentRun, Verification
from models.audit import AuditLog
from services.evidence import (
    diff_paths,
    required_checks,
    test_harness,
    tests_removed,
    verdict_basis,
)
from services.evidence.evidence_origin import PLATFORM
from services.evidence.review_changes import run_changes
from services.evidence.verification import check_tests_run, verify_agent_run
from services.platform import api_tokens
from sqlmodel import select
from verification_helpers import _ingest, _make_company, _payload, _verify

WRITTEN = {
    "workspace_writes": [
        {"path": "backend/app/sso.py", "status": "written", "sha256": "a" * 64}
    ],
    "expected": {"backend/app/sso.py": "a" * 64},
}


def test_code_needs_a_test_observation_and_docs_do_not():
    assert required_checks.required(["backend/app/sso.py"]) == ["tests_run"]
    assert required_checks.required(["docs/SSO.md", "changelog.d/1.md"]) == []
    assert required_checks.required(["LICENSE", "notes.txt"]) == []
    assert required_checks.required([]) == []


def test_a_missing_test_run_is_unverifiable_with_the_reason():
    [added] = required_checks.missing(["a.py", "b.ts", "README.md"], {}, [])
    assert added["name"] == "tests_run"
    assert added["outcome"] == "unverifiable"
    assert "a.py, b.ts" in added["observation"]
    assert "README.md" not in added["observation"]


def test_a_test_run_or_an_independent_ci_satisfies_it():
    ran = [{"name": "tests_run", "outcome": "pass"}]
    assert required_checks.missing(["a.py"], {}, ran) == []
    ci = {"ci": {"source": "github", "conclusion": "success"}}
    assert required_checks.missing(["a.py"], ci, []) == []
    # A CI entry without a conclusion observed nothing.
    assert required_checks.missing(["a.py"], {"ci": {"source": "x"}}, [])


def test_many_paths_are_named_briefly():
    paths = [f"m{i}.py" for i in range(8)]
    [added] = required_checks.missing(paths, {}, [])
    assert "and 3 more" in added["observation"]


def _run(session, files):
    company = Company(company_name=f"Req {uuid4().hex[:6]}")
    session.add(company)
    session.commit()
    run = AgentRun(
        company_id=company.id,
        external_ref=f"task-{uuid4().hex[:6]}",
        producer="le-fabrique-task-worker",
        claims={"files": files, "summary": "Done, tests pass."},
        artifact_text="".join(f"# Artifact: {f}\nx = 1\n" for f in files),
        artifact_digest="d",
        artifact_size=1,
    )
    session.add(run)
    session.commit()
    return run


def test_files_written_and_nothing_else_is_no_longer_verified(sqlite_session):
    """The shape of the 57 'verified' rows of sprint 3: files present, no test run."""
    run = _run(sqlite_session, ["backend/app/sso.py"])
    verification = verify_agent_run(sqlite_session, run, dict(WRITTEN))
    assert verification.verdict == "unverifiable"
    names = {c["name"]: c["outcome"] for c in verification.checks}
    assert names["files_written"] == "pass"
    assert names["tests_run"] == "unverifiable"
    assert verification.evidence["verdict_policy"]["required"] == ["tests_run"]


def test_the_reason_the_delivery_recorded_is_kept(sqlite_session):
    run = _run(sqlite_session, ["backend/app/sso.py"])
    evidence = dict(WRITTEN) | {
        "test_run": {
            "command": None,
            "reason": "tests are disabled for this deployment",
        }
    }
    verification = verify_agent_run(sqlite_session, run, evidence)
    tests_run = [c for c in verification.checks if c["name"] == "tests_run"]
    assert len(tests_run) == 1  # recorded once, not added twice
    assert "tests are disabled" in tests_run[0]["observation"]


def test_a_passing_run_is_verified_and_docs_need_none(sqlite_session):
    run = _run(sqlite_session, ["backend/app/sso.py"])
    evidence = dict(WRITTEN) | {
        "test_run": {"command": "pytest", "exit_code": 0, "output_tail": "1 passed"},
        "ci": {"source": "workspace daemon", "conclusion": "success"},
    }
    assert verify_agent_run(sqlite_session, run, evidence).verdict == "verified"

    docs = _run(sqlite_session, ["docs/SSO.md"])
    written = {
        "workspace_writes": [
            {"path": "docs/SSO.md", "status": "written", "sha256": "b" * 64}
        ],
        "expected": {"docs/SSO.md": "b" * 64},
    }
    verification = verify_agent_run(sqlite_session, docs, written)
    assert verification.verdict == "verified"
    assert verification.evidence["verdict_policy"]["required"] == []


# --- verified needs an observation (issue #957) ---------------------------------


def _settled(name, evidence=None, outcome="pass", origin=PLATFORM):
    checks = [
        {"name": "artifact_nonempty", "outcome": "pass", "observation": "9 bytes"},
        {"name": name, "outcome": outcome, "observation": "seen"},
    ]
    return verdict_basis.settle(checks, evidence, origin), checks


@pytest.mark.parametrize(
    ("name", "evidence"),
    [
        ("tests_run", {"test_run": {"exit_code": 0, "output_tail": "3 passed"}}),
        ("required_commands", {"command_runs": [{"kind": "static", "exit_code": 0}]}),
        ("application_started", {}),
        ("docs_build", {}),
        ("files_written", {"workspace_writes": [{"path": "a", "status": "written"}]}),
        ("files_written", {"workspace_writes": [{"path": "a", "status": "deleted"}]}),
        ("claimed_tests_evidenced", {"ci": {"conclusion": "success"}}),
    ],
)
def test_an_observation_the_platform_made_verifies(name, evidence):
    verdict, checks = _settled(name, evidence)
    assert verdict == "verified"
    assert [c.get("basis") for c in checks] == [None, "observation"]


@pytest.mark.parametrize(
    ("name", "evidence"),
    [
        # Nothing to look at.
        ("files_written", {"workspace_writes": []}),
        ("files_written", {"workspace_writes": [{"path": "a", "status": "refused"}]}),
        ("claimed_tests_evidenced", {}),
        ("claimed_tests_evidenced", {"ci": {"conclusion": None}}),
        ("tests_run", {}),
        ("tests_run", {"test_run": {"exit_code": 0, "output_tail": "all good"}}),
        ("required_commands", {}),
        # What the producer sent, a record or a classification.
        ("claimed_files_present", {}),
        ("standards", {}),
        ("risk_tier", {}),
        ("tools_used", {"tool_calls": [{"tool": "read"}]}),
        ("grounded", {}),
        # A check nobody has classified earns nothing.
        ("a_check_from_tomorrow", {}),
    ],
)
def test_a_check_that_observed_nothing_does_not_verify(name, evidence):
    verdict, checks = _settled(name, evidence)
    assert verdict == "unverifiable"
    assert checks[-1]["name"] == verdict_basis.CHECK_NAME
    assert checks[-1]["cause"] == verdict_basis.NOTHING_OBSERVED


@pytest.mark.parametrize("outcome", ["refuted", "unverifiable"])
def test_a_refutation_or_a_gap_already_named_needs_no_other_reason(outcome):
    verdict, checks = _settled("standards", outcome=outcome)
    assert verdict == outcome
    assert len(checks) == 2


def test_a_text_only_answer_of_the_factory_is_unverifiable(sqlite_session):
    run = _run(sqlite_session, [])
    run.claims = {"files": [], "summary": "Here is my analysis."}
    run.artifact_text = "Here is my analysis."
    verification = verify_agent_run(sqlite_session, run, {"tool_calls": []})
    assert verification.verdict == "unverifiable"
    assert verification.checks[-1]["name"] == verdict_basis.CHECK_NAME


def test_a_deletion_the_daemon_reported_with_its_tests_stays_verified(sqlite_session):
    run = _run(sqlite_session, [])
    run.claims = {"files": [], "summary": "Removed the old module."}
    run.artifact_text = "Removed the old module."
    evidence = {
        "workspace_writes": [{"path": "old.py", "status": "deleted", "diff": ""}],
        "test_run": {"command": "pytest", "exit_code": 0, "output_tail": "4 passed"},
    }
    names = {
        c["name"]: c.get("basis")
        for c in verify_agent_run(sqlite_session, run, evidence).checks
    }
    assert names["files_written"] == names["tests_run"] == "observation"


# --- the paths a diff names ------------------------------------------------------

GIT_DIFF = (
    "diff --git a/app/auth.py b/app/auth.py\n--- a/app/auth.py\n+++ b/app/auth.py\n"
    "@@ -1 +1 @@\n-a = 1\n+a = 2\n"
)


@pytest.mark.parametrize(
    ("text", "paths"),
    [
        (GIT_DIFF, ["app/auth.py"]),
        ("Here it is:\n\n" + GIT_DIFF, ["app/auth.py"]),
        (GIT_DIFF.replace("\n", "\r\n"), ["app/auth.py"]),
        # No ``diff --git`` line, with timestamps.
        ("--- a/x.py\t2026-01-01\n+++ b/x.py\t2026-01-02\n", ["x.py"]),
        ("--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+a\n", ["new.py"]),
        ("--- a/gone.py\n+++ /dev/null\n", ["gone.py"]),
        # No prefixes, and git's other prefixes.
        ("diff --git src/x.py src/x.py\n", ["src/x.py"]),
        ("diff --git i/src/x.py w/src/x.py\n", ["src/x.py"]),
        # A rename names both sides; a binary file has no hunks.
        (
            "diff --git a/old.py b/new.py\nrename from old.py\nrename to new.py\n",
            ["new.py", "old.py"],
        ),
        (
            "diff --git a/k.bin b/k.bin\nBinary files a/k.bin and b/k.bin differ\n",
            ["k.bin"],
        ),
        # Spaces, and git's quoting of a name outside ASCII.
        ("diff --git a/my app.py b/my app.py\n", ["my app.py"]),
        ('--- /dev/null\n+++ "b/caf\\303\\251.py"\n', ["café.py"]),
        ('diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n', ["café.py"]),
        ("no diff here\n--- \n", []),
        (None, []),
    ],
)
def test_the_paths_a_diff_names(text, paths):
    assert sorted(diff_paths.paths_in(text)) == sorted(paths)


def test_an_undeclared_code_diff_sets_the_tier_and_needs_tests(sqlite_session):
    run = _run(sqlite_session, [])
    run.producer, run.claims = "copilot", {"summary": "small cleanup"}
    run.artifact_text = GIT_DIFF
    verification = verify_agent_run(sqlite_session, run, None)
    checks = {c["name"]: c for c in verification.checks}
    assert verification.verdict == "unverifiable"
    assert checks["risk_tier"]["tier"] == "high"
    assert "app/auth.py" in checks["tests_run"]["observation"]
    assert verification.evidence["verdict_policy"]["required"] == ["tests_run"]


def test_a_diff_quoted_in_a_delivered_document_changes_nothing(sqlite_session):
    """The daemon's report says what changed; the document only quotes a diff."""
    run = _run(sqlite_session, ["docs/HOWTO.md"])
    run.artifact_text = f"docs/HOWTO.md\n{GIT_DIFF}"
    evidence = {"workspace_writes": [{"path": "docs/HOWTO.md", "status": "written"}]}
    run.claims = {"files": ["docs/HOWTO.md"], "summary": "Wrote docs/HOWTO.md"}
    verification = verify_agent_run(sqlite_session, run, evidence)
    checks = {c["name"]: c for c in verification.checks}
    assert checks["risk_tier"]["tier"] == "low"
    assert "tests_run" not in checks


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


# A test run counts towards ``verified`` only when it shows that a test ran (#975).


@pytest.mark.parametrize(
    ("exit_code", "output", "verdict"),
    [
        (0, "3 passed in 0.1s", "verified"),
        (0, "all good", "unverifiable"),  # How many passed is unknown.
        (0, "> Task :test", "unverifiable"),  # Ran, without saying how many passed.
        (0, "3 skipped in 0.1s", "unverifiable"),
        (1, "1 failed in 0.1s", "refuted"),
    ],
)
def test_a_test_run_counts_only_when_it_shows_a_test_ran(exit_code, output, verdict):
    run = {"command": "x", "exit_code": exit_code, "output_tail": output}
    evidence = {"test_run": run}
    checks = [check_tests_run(evidence)]
    assert verdict_basis.settle(checks, evidence, PLATFORM) == verdict
    # The run restated as the workspace's own CI conclusion adds nothing to it.
    evidence["ci"] = {"source": "workspace daemon", "conclusion": "success"}
    claimed = {"name": "claimed_tests_evidenced", "outcome": "pass"}
    assert verdict_basis.observes(claimed, evidence) is (verdict != "unverifiable")
    # Nor does the same suite run in its folder.
    suite = {"command_runs": [{"kind": "suite", "folder": "a", **run}]}
    required = {"name": "required_commands", "outcome": "pass"}
    assert verdict_basis.observes(required, suite) is (verdict != "unverifiable")
    lint = {"command_runs": [{"kind": "static", "exit_code": 0}]}
    assert verdict_basis.observes(required, lint)


def test_the_guards_that_hold_a_delivery_are_classified_as_context():
    names = {test_harness.CHECK_NAME, tests_removed.CHECK_NAME}
    assert names <= verdict_basis.CONTEXT
