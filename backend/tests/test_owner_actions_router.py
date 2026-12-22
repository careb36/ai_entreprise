"""Owner actions from the app (issue #701, ``docs/design/owner-actions.md``).

Only a signed-in Owner may see, preview, start or cancel an action: a
Manager and an Owner's API token get 403. An action on the deployment also
needs its operator (``OPERATOR_EMAILS``). The checkout is one folder name,
never a path. A start must echo the confirmation's digest, one run of an
action runs at a time, a run is cancelled on request, and start, cancel and
finish are rows of the company's hash chain. The inbox lists the actions for
an Owner. No job is launched here (``owner_action_runner.launch`` is
replaced); the job has its own tests (``test_owner_action_runner.py``).
"""

import secrets
from dataclasses import replace

import audit_signing
import pytest
from audit_chain import verify_chain
from auth_policy import operator_refusal
from config import settings
from models import (
    AuditLog,
    Company,
    CompanyMember,
    OwnerActionRun,
    SsoConnection,
    SsoDomain,
    SsoIdentity,
    User,
)
from services.management import owner_action_runner, owner_actions, self_host_snapshot
from services.platform import api_tokens
from sqlmodel import select
from test_git_workflow import _member, enforcement  # noqa: F401

NAME = owner_actions.SELF_HOST
PARAMS = {
    "checkout_name": "lf-701",
    "scope": "S",
    "timeout_seconds": 600,
    "token_budget": 50000,
}


@pytest.fixture(autouse=True)
def _audit(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "audit"))
    key = secrets.token_hex(16)
    monkeypatch.setattr(audit_signing, "_configured_key", lambda: key)
    monkeypatch.setattr(settings, "OPERATOR_EMAILS", "")


def _operator(session, company_id):
    """An Owner of the company who is also an operator of the deployment."""
    headers = _member(session, company_id, "Owner")
    user = session.exec(select(User).order_by(User.id.desc())).first()
    settings.OPERATOR_EMAILS += f",{user.email}"  # the fixture restores it
    return headers


@pytest.fixture
def launched(monkeypatch, tmp_path):
    """The job is not run: each launch is recorded instead."""
    calls = []
    monkeypatch.setattr(
        owner_action_runner,
        "launch",
        lambda app, nats, run, engine: calls.append(run.id),
    )
    monkeypatch.setattr(self_host_snapshot, "harness_dir", lambda: tmp_path)
    return calls


def _owner_token(session, company_id):
    """An Owner's API token, with the highest role a token may have."""
    user = User(
        email=f"owner-{secrets.token_hex(4)}@example.com",
        full_name="O",
        password_hash="x",
    )
    session.add(user)
    session.commit()
    session.add(
        CompanyMember(company_id=company_id, user_id=user.id, human_role="Owner")
    )
    session.commit()
    _, raw = api_tokens.create_token(
        session, company_id, "ci", role="Manager", created_by_user_id=user.id
    )
    return {"Authorization": f"Bearer {raw}"}


def _company(session):
    company = Company(company_name=f"Owner actions {secrets.token_hex(3)}")
    session.add(company)
    session.commit()
    session.refresh(company)
    return company


def _preview(client, company_id, headers, params=PARAMS):
    response = client.post(
        f"/v1/owner_actions/{NAME}/preview",
        json={"company_id": company_id, "params": params},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _start(client, company_id, headers, params=PARAMS, confirmation=None):
    if confirmation is None:
        confirmation = _preview(client, company_id, headers, params)["confirmation"]
    return client.post(
        f"/v1/owner_actions/{NAME}/runs",
        json={"company_id": company_id, "params": params, "confirmation": confirmation},
        headers=headers,
    )


def test_only_a_signed_in_owner_sees_or_starts_an_action(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
):
    company = _company(sqlite_session)
    owner = _operator(sqlite_session, company.id)
    manager = _member(sqlite_session, company.id, "Manager")
    token = _owner_token(sqlite_session, company.id)
    body = {"company_id": company.id, "params": PARAMS}

    assert (
        test_client.get(f"/v1/owner_actions?company_id={company.id}").status_code == 401
    )
    for headers in (manager, token):
        assert (
            test_client.get(
                f"/v1/owner_actions?company_id={company.id}", headers=headers
            ).status_code
            == 403
        )
        assert (
            test_client.post(
                f"/v1/owner_actions/{NAME}/preview", json=body, headers=headers
            ).status_code
            == 403
        )
        start = test_client.post(
            f"/v1/owner_actions/{NAME}/runs",
            json={**body, "confirmation": "x"},
            headers=headers,
        )
        assert start.status_code == 403
    assert launched == []

    listing = test_client.get(
        f"/v1/owner_actions?company_id={company.id}", headers=owner
    )
    assert listing.status_code == 200
    entry = listing.json()["actions"][0]
    assert (
        entry["name"] == NAME and entry["issue"] == 701 and entry["available"] is True
    )
    assert set(entry["params"]) == {
        "checkout_name",
        "scope",
        "timeout_seconds",
        "token_budget",
        "urgent",
    }
    assert "sprint_id" in entry["records"] and "agent_run_ids" in entry["records"]


@pytest.mark.parametrize(
    "name",
    [
        "../escape",
        "/home/someone/la-fabrique",
        "a/b",
        "..",
        ".",
        "",
        "Upper",
        "x" * 64,
        "a\\b",
    ],
)
def test_the_checkout_is_one_folder_name_never_a_path(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
    name,
):
    company = _company(sqlite_session)
    owner = _operator(sqlite_session, company.id)
    response = test_client.post(
        f"/v1/owner_actions/{NAME}/preview",
        json={"company_id": company.id, "params": {**PARAMS, "checkout_name": name}},
        headers=owner,
    )
    assert response.status_code == 422
    started = _start(
        test_client, company.id, owner, {**PARAMS, "checkout_name": name}, "digest"
    )
    assert started.status_code == 422
    assert launched == []


def test_unknown_parameters_and_out_of_range_values_are_refused(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
):
    company = _company(sqlite_session)
    owner = _operator(sqlite_session, company.id)
    for params in (
        {**PARAMS, "command": "rm -rf /"},
        {**PARAMS, "token_budget": 10**9},
        {**PARAMS, "timeout_seconds": 5},
        {**PARAMS, "scope": "XL"},
    ):
        response = test_client.post(
            f"/v1/owner_actions/{NAME}/preview",
            json={"company_id": company.id, "params": params},
            headers=owner,
        )
        assert response.status_code == 422, params


def test_the_confirmation_shows_cost_and_effect_and_must_be_echoed(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
):
    company = _company(sqlite_session)
    owner = _operator(sqlite_session, company.id)
    shown = _preview(test_client, company.id, owner, {**PARAMS, "urgent": True})
    assert shown["cost"]["token_budget"] == 50000
    assert shown["cost"]["max_seconds"] == 600 + owner_actions.CHECKOUT_SECONDS
    assert [e["key"] for e in shown["effect"]] == [
        "copy",
        "company",
        "sprint",
        "wait",
        "sandbox",
        "urgent",
    ]
    assert shown["effect"][0]["values"] == {"name": "lf-701"}
    # The digest of other parameters does not start this run (O2).
    other = _preview(test_client, company.id, owner)["confirmation"]
    refused = _start(test_client, company.id, owner, {**PARAMS, "urgent": True}, other)
    assert refused.status_code == 409
    assert launched == []
    started = _start(
        test_client,
        company.id,
        owner,
        {**PARAMS, "urgent": True},
        shown["confirmation"],
    )
    assert started.status_code == 202, started.text
    assert started.json()["params"]["urgent"] is True
    assert launched == [started.json()["id"]]


def test_one_run_at_a_time_then_cancel_and_the_chain_holds_each_step(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
):
    company = _company(sqlite_session)
    other_company = _company(sqlite_session)
    owner = _operator(sqlite_session, company.id)
    other_owner = _operator(sqlite_session, other_company.id)
    first = _start(test_client, company.id, owner)
    assert first.status_code == 202
    run_id = first.json()["id"]
    # A second run, even from another company, waits for the first (the daemon is shared).
    second = _start(test_client, other_company.id, other_owner)
    assert second.status_code == 409
    assert second.json()["detail"]["running_run_id"] == run_id
    assert launched == [run_id]
    # Another company's Owner cannot read or cancel it.
    assert (
        test_client.get(
            f"/v1/owner_actions/{NAME}/runs/{run_id}?company_id={other_company.id}",
            headers=other_owner,
        ).status_code
        == 404
    )

    cancel = test_client.post(
        f"/v1/owner_actions/{NAME}/runs/{run_id}/cancel",
        json={"company_id": company.id},
        headers=owner,
    )
    assert cancel.status_code == 200 and cancel.json()["cancel_requested_at"]
    assert owner_actions.cancel_requested(sqlite_session, run_id)
    owner_actions.finish(
        sqlite_session, run_id, "cancelled", None, "cancelled", {"sprint_id": None}
    )
    again = test_client.post(
        f"/v1/owner_actions/{NAME}/runs/{run_id}/cancel",
        json={"company_id": company.id},
        headers=owner,
    )
    assert again.status_code == 409
    view = test_client.get(
        f"/v1/owner_actions/{NAME}/runs/{run_id}?company_id={company.id}", headers=owner
    ).json()
    assert view["status"] == "cancelled" and view["observations"]["finished_at"]

    rows = sqlite_session.exec(
        select(AuditLog)
        .where(AuditLog.interaction_id == f"owner_action:{run_id}")
        .order_by(AuditLog.id)
    ).all()
    assert [r.action for r in rows] == [
        "owner_action_started",
        "owner_action_cancel_requested",
        "owner_action_finished",
    ]
    assert all(
        r.agent_id.startswith("human:") and r.company_id == company.id for r in rows
    )
    assert rows[-1].result["status"] == "cancelled"
    assert verify_chain(sqlite_session, company.id)["status"] == "intact"
    # Now the next run may start.
    assert _start(test_client, other_company.id, other_owner).status_code == 202


def test_a_missing_harness_makes_the_action_unavailable(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr(self_host_snapshot, "harness_dir", lambda: None)
    company = _company(sqlite_session)
    owner = _operator(sqlite_session, company.id)
    entry = test_client.get(
        f"/v1/owner_actions?company_id={company.id}", headers=owner
    ).json()["actions"][0]
    assert (entry["available"], entry["reason"]) == (False, "harness_not_found")
    assert _start(test_client, company.id, owner).status_code == 503
    assert sqlite_session.exec(select(OwnerActionRun)).all() == []


def test_the_inbox_lists_the_actions_for_an_owner_only(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
):
    company = _company(sqlite_session)
    owner = _operator(sqlite_session, company.id)
    viewer = _member(sqlite_session, company.id, "Viewer")
    mine = test_client.get(f"/v1/inbox?company_id={company.id}", headers=owner).json()
    assert mine["owner_actions"][0] == {"name": NAME, "issue": 701}
    plain = _member(sqlite_session, company.id, "Owner")
    theirs = test_client.get(f"/v1/inbox?company_id={company.id}", headers=plain)
    assert theirs.json()["owner_actions"] == []  # none is hers to run
    assert (
        test_client.get(f"/v1/inbox?company_id={company.id}", headers=viewer).json()[
            "owner_actions"
        ]
        == []
    )
    assert (
        owner_actions.matching(
            "run scripts/self_host/self_host.py --container-mode once"
        )
        == NAME
    )
    assert owner_actions.matching("fix the login form") is None


EVERY_ACTION = sorted(owner_actions.CATALOGUE)


def _calls(company_id, name, run_id=1):
    base = f"/v1/owner_actions/{name}"
    return (
        ("POST", f"{base}/preview", {"company_id": company_id, "params": {}}),
        (
            "POST",
            f"{base}/runs",
            {"company_id": company_id, "params": {}, "confirmation": "x"},
        ),
        ("POST", f"{base}/runs/{run_id}/cancel", {"company_id": company_id}),
        ("GET", f"{base}/options?company_id={company_id}", None),
    )


@pytest.mark.parametrize("name", EVERY_ACTION)
@pytest.mark.parametrize(
    "listed,code",
    [("", "operator_not_configured"), ("ops@example.com", "not_operator")],
)
def test_an_action_on_the_deployment_needs_its_operator(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
    monkeypatch,
    name,
    listed,
    code,
):
    company = _company(sqlite_session)
    owner = _member(sqlite_session, company.id, "Owner")
    monkeypatch.setattr(settings, "OPERATOR_EMAILS", listed)
    for method, url, body in _calls(company.id, name):
        refused = test_client.request(method, url, json=body, headers=owner)
        assert refused.status_code == 403, (url, refused.text)
        assert refused.json()["detail"]["code"] == code, url
    assert launched == []
    assert sqlite_session.exec(select(OwnerActionRun)).all() == []
    # The page still loads, and says why.
    listing = test_client.get(
        f"/v1/owner_actions?company_id={company.id}", headers=owner
    ).json()["actions"]
    entry = next(a for a in listing if a["name"] == name)
    assert (entry["available"], entry["reason"]) == (False, code)


def test_an_operator_must_also_own_the_company(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
):
    company, other = _company(sqlite_session), _company(sqlite_session)
    operator = _operator(sqlite_session, other.id)
    response = test_client.post(
        f"/v1/owner_actions/{NAME}/preview",
        json={"company_id": company.id, "params": PARAMS},
        headers=operator,
    )
    assert response.status_code == 403


def test_a_company_scoped_action_would_need_only_its_owner(
    sqlite_session,
    test_client,
    enforcement,  # noqa: F811
    launched,
    monkeypatch,
):
    spec = replace(owner_actions.CATALOGUE[NAME], operator=False)
    monkeypatch.setitem(owner_actions.CATALOGUE, NAME, spec)
    company = _company(sqlite_session)
    owner = _member(sqlite_session, company.id, "Owner")
    assert _start(test_client, company.id, owner).status_code == 202
    inbox = test_client.get(f"/v1/inbox?company_id={company.id}", headers=owner).json()
    assert [a["name"] for a in inbox["owner_actions"]] == [NAME]


def test_the_catalogue_is_the_operators_unless_reviewed():
    """A new entry is the operator's by default; opening one is a decision."""
    assert [n for n, a in owner_actions.CATALOGUE.items() if not a.operator] == []


@pytest.mark.parametrize(
    "domain_status,enabled,identity_email,expected",
    [
        ("verified", True, None, "operator_sso_required"),
        ("verified", True, "someone-else@{domain}", "operator_sso_required"),
        ("verified", True, "{email}", None),
        ("unverified", True, None, None),
        ("verified", False, None, None),
    ],
)
def test_where_sso_vouches_for_the_domain_the_operator_holds_that_identity(
    sqlite_session, monkeypatch, domain_status, enabled, identity_email, expected
):
    domain = f"{secrets.token_hex(4)}.example"
    issuer = f"https://idp.{domain}"
    user = User(email=f"ops@{domain}", full_name="Ops", password_hash="x")
    company = _company(sqlite_session)
    sqlite_session.add(user)
    sqlite_session.add(
        SsoConnection(
            company_id=company.id,
            slug=domain.split(".")[0],
            issuer=issuer,
            client_id="app",
            enabled=enabled,
        )
    )
    sqlite_session.add(
        SsoDomain(company_id=company.id, domain=domain, token="t", status=domain_status)
    )
    sqlite_session.commit()
    if identity_email:
        address = identity_email.format(domain=domain, email=f"Ops@{domain}")
        sqlite_session.add(
            SsoIdentity(user_id=user.id, issuer=issuer, subject="s", email=address)
        )
        sqlite_session.commit()
    monkeypatch.setattr(settings, "OPERATOR_EMAILS", f" OPS@{domain} , x@y.example")
    assert operator_refusal(sqlite_session, user) == expected
    assert operator_refusal(sqlite_session, None) == "not_operator"
