"""The platform's own reading of a pull request's CI (``producers/ci_observation.py``).

A run made outside the factory is ``verified`` only from what the backend read
of its head commit's checks, through the company's own binding and within its
forge policy; a failure refutes it; whatever could not be read, is not finished
or is about another commit, repository or diff leaves it ``unverifiable``. The
webhook only signals that checks finished. GitHub is a stand-in here
(``FakeGitHub``): no request leaves the test.
"""

import hashlib
import hmac
import json

import crypto
import httpx
import pytest
from config import settings
from cryptography.fernet import Fernet
from models.agent_run import AgentRun, Verification
from models.audit import AuditLog
from models.company import Company
from services.contracts import verdict_gaps
from services.evidence import ci_conclusion, evidence_origin, verdict_basis
from services.evidence.verification import verify_agent_run
from services.producers import github_adapter
from sqlmodel import select

SHA, OLD_SHA = "a" * 40, "b" * 40
REPO = "acme/shop"
DIFF = (
    "diff --git a/app/api.py b/app/api.py\n--- a/app/api.py\n+++ b/app/api.py\n+x = 1\n"
)
SIGNING = "stand-in-hook-key"


def check_run(name="tests", conclusion="success", app="github-actions", sha=SHA):
    status = "completed" if conclusion else "in_progress"
    return {
        "name": name,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "app": {"slug": app} if app else None,
    }


def suite(status, conclusion=None, runs=0, app="github-actions", repo=REPO):
    return {
        "head_sha": SHA,
        "status": status,
        "conclusion": conclusion,
        "latest_check_runs_count": runs,
        "app": {"slug": app, "name": app},
        "repository": {"full_name": repo},
    }


class FakeGitHub:
    """The endpoints the reading uses, over plain lists."""

    def __init__(self):
        self.head, self.base, self.diff = SHA, REPO, DIFF
        self.author = {"login": "contributor", "type": "User"}
        self.runs, self.suites, self.statuses = [check_run()], [], []
        self.status_sha, self.status_repo = SHA, REPO
        self.page_size, self.refuse, self.total = 100, {}, None
        self.asked, self.tokens = [], set()

    def _page(self, url, params, key, items, **more):
        page = int(httpx.URL(url).params.get("page", 1))
        start = (page - 1) * self.page_size
        body = {
            "total_count": len(items) if self.total is None else self.total,
            key: items[start : start + self.page_size],
            **more,
        }
        links = {}
        if start + self.page_size < len(items):
            following = str(httpx.URL(url).copy_with(query=None)) + f"?page={page + 1}"
            links = {"Link": f'<{following}>; rel="next"'}
        return httpx.Response(200, json=body, headers=links)

    def get(self, url, headers=None, params=None, timeout=None):
        path = httpx.URL(url).path
        self.asked.append(path)
        self.tokens.add((headers or {}).get("Authorization"))
        request = httpx.Request("GET", url)
        for ending, answer in self.refuse.items():
            if path.endswith(ending):
                if isinstance(answer, Exception):
                    raise answer
                answer.request = request
                return answer
        if path.endswith("/check-runs"):
            response = self._page(url, params, "check_runs", self.runs)
        elif path.endswith("/check-suites"):
            response = self._page(url, params, "check_suites", self.suites)
        elif path.endswith("/status"):
            about = {
                "sha": self.status_sha,
                "repository": {"full_name": self.status_repo},
            }
            response = self._page(url, params, "statuses", self.statuses, **about)
        elif "diff" in headers["Accept"]:
            response = httpx.Response(200, text=self.diff)
        else:
            pr = {
                "head": {"sha": self.head},
                "base": {"repo": {"full_name": self.base}},
                "user": self.author,
            }
            response = httpx.Response(200, json=pr)
        response.request = request
        return response


@pytest.fixture
def github(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path))
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(crypto, "_configured_key", lambda: key)
    fake = FakeGitHub()
    monkeypatch.setattr(github_adapter.httpx, "get", fake.get)
    return fake


def _company(session, client, policy="fetch", bind=True):
    company = Company(company_name="Shop", forge_policy=policy)
    session.add(company)
    session.commit()
    if bind:
        bound = client.post(
            "/v1/integrations/github/bindings",
            json={
                "company_id": company.id,
                "owner": "acme",
                "repo": "shop",
                "webhook_secret": SIGNING,
            },
        )
        assert bound.status_code == 201
    return company.id


def _ingest(client, company_id, **overrides):
    payload = {
        "company_id": company_id,
        "external_ref": f"github:{REPO}#7",
        "producer": "copilot",
        "subject": {"head_sha": SHA},
        "artifact": DIFF,
        "claims": {"title": "Add the endpoint", "body": "All tests pass"},
        **overrides,
    }
    return client.post("/v1/agent_runs", json=payload).json()


def _verify(client, run, evidence=None):
    response = client.post(
        f"/v1/agent_runs/{run['id']}/verify",
        json={"company_id": run["company_id"], "evidence": evidence},
    )
    assert response.status_code == 201
    return response.json()


def _named(verification, name=ci_conclusion.CHECK_NAME):
    return next((c for c in verification["checks"] if c["name"] == name), None)


def _webhook(client, event, body):
    raw = json.dumps({"repository": {"full_name": "Acme/Shop"}, **body}).encode()
    mac = hmac.new(SIGNING.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(
        "/v1/integrations/github/webhook",
        content=raw,
        headers={"X-Hub-Signature-256": f"sha256={mac}", "X-GitHub-Event": event},
    )


SUITE_ENDED = {"action": "completed", "check_suite": {"head_sha": SHA}}


def _verifications(session, run):
    return session.exec(
        select(Verification).where(Verification.agent_run_id == run["id"])
    ).all()


# --- what the reading gives a run --------------------------------------------


@pytest.mark.parametrize("claims", [{"body": "All tests pass"}, {"title": "Add it"}])
def test_a_pull_request_whose_checks_passed_is_verified(
    github, sqlite_session, test_client, claims
):
    github.runs = [check_run(), check_run("lint", "skipped")]
    run = _ingest(test_client, _company(sqlite_session, test_client), claims=claims)

    verified = _verify(test_client, run)

    assert verified["verdict"] == "verified"
    assert "ci_conclusion" in verified["rests_on"]
    assert verified["evidence_origin"] == {
        "kind": "platform",
        "asked_by": {"kind": "anonymous", "id": None, "supplied": False},
    }
    ci = verified["evidence"]["ci"]
    assert (ci["repository"], ci["commit"], ci["conclusion"]) == (REPO, SHA, "success")
    assert ci["read_at"]
    assert [(c["name"], c["conclusion"]) for c in ci["checks"]] == [
        ("lint", "skipped"),
        ("tests", "success"),
    ]
    audit = sqlite_session.exec(
        select(AuditLog).where(AuditLog.action == "agent_run_verified")
    ).all()[-1]
    assert audit.details["evidence_origin"] == verified["evidence_origin"]


@pytest.mark.parametrize("claims", [{"body": "All tests pass"}, {"title": "Add it"}])
@pytest.mark.parametrize("ended", ["failure", "timed_out"])
def test_a_failed_check_refutes_claimed_or_not(
    github, sqlite_session, test_client, claims, ended
):
    github.runs = [check_run("lint"), check_run("tests", ended), check_run("e2e", None)]
    run = _ingest(test_client, _company(sqlite_session, test_client), claims=claims)

    refuted = _verify(test_client, run)

    assert refuted["verdict"] == "refuted"
    assert _named(refuted)["outcome"] == "refuted"
    assert "'tests'" in _named(refuted)["observation"]


@pytest.mark.parametrize(
    ("change", "cause"),
    [
        ({"runs": []}, "no_checks"),
        ({"runs": [check_run(), check_run("e2e", None)]}, "pending"),
        ({"suites": [suite("queued")]}, "pending"),
        ({"suites": [suite("in_progress", runs=1, app="other-ci")]}, "pending"),
        ({"suites": [suite("completed", "action_required")]}, "inconclusive"),
        ({"suites": [suite("completed", "startup_failure")]}, "inconclusive"),
        ({"runs": [check_run(), check_run("e2e", "cancelled")]}, "inconclusive"),
        ({"runs": [check_run(), check_run("e2e", "stale")]}, "inconclusive"),
        ({"runs": [check_run(), check_run("e2e", "a_new_word")]}, "inconclusive"),
        ({"statuses": [{"context": "ci/x", "state": "pending"}]}, "pending"),
        ({"statuses": [{"context": "ci/x", "state": "error"}]}, "inconclusive"),
        ({"runs": [check_run(conclusion="skipped")]}, "not_independent"),
        ({"runs": [check_run(conclusion="neutral")]}, "not_independent"),
        ({"runs": [check_run(app=None)]}, "not_independent"),
        (
            {"runs": [], "statuses": [{"context": "ci/x", "state": "success"}]},
            "not_independent",
        ),
        (
            {
                "runs": [check_run(app="helper")],
                "author": {"login": "helper[bot]", "type": "Bot"},
            },
            "not_independent",
        ),
        (
            {
                "runs": [check_run(app="copilot-swe-agent")],
                "author": {
                    "login": "Copilot",
                    "html_url": "https://github.com/apps/copilot-swe-agent",
                },
            },
            "not_independent",
        ),
        ({"head": OLD_SHA}, "other_commit"),
        ({"base": "acme/other"}, "other_repository"),
        ({"diff": DIFF + "+y = 2\n"}, "other_diff"),
        ({"runs": [check_run(sha=OLD_SHA)]}, "unreadable"),
        (
            {"suites": [suite("completed", "failure", repo="acme/other")]},
            "unreadable",
        ),
        ({"status_sha": OLD_SHA}, "unreadable"),
        ({"status_repo": "acme/other"}, "unreadable"),
        ({"total": 9}, "unreadable"),
        ({"runs": [check_run()] * 21, "page_size": 2}, "unreadable"),
        ({"refuse": {"/check-runs": httpx.Response(500)}}, "unreadable"),
        ({"refuse": {"/check-runs": httpx.Response(200, text="<html>")}}, "unreadable"),
        ({"refuse": {"/status": httpx.ConnectTimeout("slow")}}, "unreadable"),
        ({"refuse": {"/pulls/7": httpx.Response(301)}}, "unreadable"),
        ({"refuse": {"/check-runs": httpx.Response(404)}}, "github_not_readable"),
        ({"refuse": {"/check-runs": httpx.Response(429)}}, "rate_limited"),
        (
            {"refuse": {"/status": httpx.Response(403, headers={"Retry-After": "60"})}},
            "rate_limited",
        ),
    ],
)
def test_what_is_not_a_finished_pass_is_never_one(
    github, sqlite_session, test_client, change, cause
):
    for name, value in change.items():
        setattr(github, name, value)
    run = _ingest(test_client, _company(sqlite_session, test_client))

    unread = _verify(test_client, run)

    assert unread["verdict"] == "unverifiable"
    assert unread["evidence"]["ci"]["conclusion"] is None
    assert _named(unread)["cause"] == cause
    assert "could not be checked" in _named(unread)["observation"]


def test_an_app_that_never_started_does_not_hold_the_run(
    github, sqlite_session, test_client
):
    github.suites = [suite("queued", app="idle-app")]
    run = _ingest(test_client, _company(sqlite_session, test_client))
    assert _verify(test_client, run)["verdict"] == "verified"


def test_a_failure_on_a_later_page_is_read(github, sqlite_session, test_client):
    github.page_size = 2
    github.runs = [check_run(f"job {i}") for i in range(5)] + [
        check_run("last", "failure")
    ]
    run = _ingest(test_client, _company(sqlite_session, test_client))
    refuted = _verify(test_client, run)
    assert refuted["verdict"] == "refuted"
    assert refuted["evidence"]["ci"]["checks_total"] == 6
    assert refuted["evidence"]["ci"]["checks"][0]["name"] == "last"


def test_a_change_to_the_ci_itself_waits_for_a_person(
    github, sqlite_session, test_client
):
    github.diff = DIFF.replace("app/api.py", ".github/workflows/ci.yml")
    run = _ingest(
        test_client, _company(sqlite_session, test_client), artifact=github.diff
    )
    held = _verify(test_client, run)
    assert held["verdict"] == "unverifiable"
    assert _named(held)["cause"] == "ci_changed"
    # The reading itself is kept as GitHub gave it.
    assert held["evidence"]["ci"]["conclusion"] == "success"


# --- the company's own way to GitHub ------------------------------------------


@pytest.mark.parametrize(
    ("company", "subject", "cause"),
    [
        ({"policy": "none"}, {"head_sha": SHA}, "forge_disabled"),
        ({}, {}, "no_commit"),
        ({}, {"head_sha": "main"}, "no_commit"),
        ({}, {"head_sha": ["a"]}, "no_commit"),
    ],
)
def test_without_a_way_to_read_nothing_is_asked(
    github, sqlite_session, test_client, company, subject, cause
):
    company_id = _company(sqlite_session, test_client, **company)
    run = _ingest(test_client, company_id, subject=subject)
    unread = _verify(test_client, run)
    assert unread["verdict"] == "unverifiable"
    assert _named(unread)["cause"] == cause
    assert github.asked == []


def test_another_companys_binding_does_not_count(github, sqlite_session, test_client):
    _company(sqlite_session, test_client)
    run = _ingest(test_client, _company(sqlite_session, test_client, bind=False))
    unread = _verify(test_client, run)
    assert unread["verdict"] == "unverifiable"
    assert _named(unread) is None
    assert unread["evidence_origin"]["kind"] == "anonymous"
    assert github.asked == []


def test_the_deployments_ceiling_holds(
    github, sqlite_session, test_client, monkeypatch
):
    monkeypatch.setattr(settings, "FORGE_POLICY_MAX", "none")
    run = _ingest(test_client, _company(sqlite_session, test_client, policy="publish"))
    assert _named(_verify(test_client, run))["cause"] == "forge_disabled"
    assert github.asked == []


def test_the_token_goes_only_where_the_operator_listed(
    github, sqlite_session, test_client, monkeypatch
):
    monkeypatch.setenv("GITHUB_TOKEN", "stand-in")
    company_id = _company(sqlite_session, test_client)
    run = _ingest(test_client, company_id)
    _verify(test_client, run)
    assert github.tokens == {None}

    github.tokens.clear()
    monkeypatch.setattr(
        settings, "GITHUB_TOKEN_REPOSITORIES", f"{company_id}:acme/shop"
    )
    _verify(test_client, run)
    assert github.tokens == {"Bearer stand-in"}


def test_a_callers_evidence_is_still_the_callers(github, sqlite_session, test_client):
    run = _ingest(test_client, _company(sqlite_session, test_client))
    supplied = _verify(
        test_client, run, {"ci": {"conclusion": "success", "source": "GitHub"}}
    )
    assert supplied["verdict"] == "unverifiable"
    assert _named(supplied) is None
    assert supplied["evidence_origin"]["kind"] == "anonymous"
    assert github.asked == []


# --- the webhook ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "body"),
    [
        ("check_suite", SUITE_ENDED),
        ("status", {"sha": SHA, "state": "success"}),
    ],
)
def test_the_webhook_reads_again_when_checks_finish(
    github, sqlite_session, test_client, event, body
):
    run = _ingest(test_client, _company(sqlite_session, test_client))
    github.runs = [check_run(conclusion=None)]
    assert _verify(test_client, run)["verdict"] == "unverifiable"
    assert _webhook(test_client, event, body).status_code == 204

    # The body's word is not used: GitHub says that the check failed.
    github.runs = [check_run(conclusion="failure")]
    answered = _webhook(test_client, event, body)

    assert answered.status_code == 202
    assert answered.json() == {"verified_runs": [run["id"]]}
    latest = _verifications(sqlite_session, run)[-1]
    assert latest.verdict == "refuted"
    assert latest.evidence_origin == {
        "kind": "platform",
        "asked_by": {"kind": "github_webhook"},
    }
    # The same reading again adds no record.
    assert _webhook(test_client, event, body).status_code == 204
    assert len(_verifications(sqlite_session, run)) == 2


@pytest.mark.parametrize(
    ("event", "body"),
    [
        ("check_suite", {"action": "requested", "check_suite": {"head_sha": SHA}}),
        ("check_suite", {"action": "completed", "check_suite": None}),
        ("check_suite", {"action": "completed", "check_suite": {"head_sha": OLD_SHA}}),
        ("check_suite", {"action": "completed", "check_suite": {"head_sha": "%"}}),
        ("status", {"sha": SHA, "state": "pending"}),
        ("check_run", {"action": "completed", "check_run": {"head_sha": SHA}}),
    ],
)
def test_another_event_reads_nothing(github, sqlite_session, test_client, event, body):
    run = _ingest(test_client, _company(sqlite_session, test_client))
    assert _webhook(test_client, event, body).status_code == 204
    assert github.asked == []
    assert _verifications(sqlite_session, run) == []


def test_the_webhook_keeps_to_the_forge_policy(github, sqlite_session, test_client):
    run = _ingest(test_client, _company(sqlite_session, test_client, policy="none"))
    assert _webhook(test_client, "check_suite", SUITE_ENDED).status_code == 204
    assert github.asked == []
    assert _verifications(sqlite_session, run) == []


# --- one run per producer and commit ---------------------------------------------


def test_two_producers_with_one_reference_are_two_runs(
    github, sqlite_session, test_client
):
    company_id = _company(sqlite_session, test_client)
    first = _ingest(test_client, company_id)
    second = _ingest(test_client, company_id, producer="claude-code")
    again = _ingest(test_client, company_id)

    assert (first["created"], second["created"], again["created"]) == (
        True,
        True,
        False,
    )
    assert again["id"] == first["id"] != second["id"]
    assert (first["version"], second["version"]) == (1, 2)
    assert sqlite_session.get(AgentRun, second["id"]).producer == "claude-code"


def test_the_same_diff_on_another_commit_is_another_run(
    github, sqlite_session, test_client
):
    company_id = _company(sqlite_session, test_client)
    first = _ingest(test_client, company_id, subject={"head_sha": OLD_SHA})
    rebased = _ingest(test_client, company_id)
    assert rebased["created"] and rebased["version"] == first["version"] + 1
    assert _verify(test_client, rebased)["verdict"] == "verified"
    assert _named(_verify(test_client, first))["cause"] == "other_commit"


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
    github, sqlite_session, status, verdict
):
    """It declares no file, and the daemon's report is still held against the
    deletions asked for; a write nobody declared is not."""
    run = _own_run(sqlite_session)
    evidence = {"workspace_writes": [{"path": "docs/old.md", "status": status}]}
    assert verify_agent_run(sqlite_session, run, evidence).verdict == verdict


def test_the_daemons_own_run_is_left_to_the_test_check(github, sqlite_session):
    """The workspace restates its test run as ``ci``; ``tests_run`` judges it,
    with what it excuses."""
    run = _own_run(sqlite_session)
    ci = {"source": "workspace daemon", "conclusion": "failure", "ref": "pytest"}
    judged = verify_agent_run(sqlite_session, run, {"ci": ci})
    assert all(c["name"] != ci_conclusion.CHECK_NAME for c in judged.checks)
