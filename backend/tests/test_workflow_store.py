"""A company's stored workflow definitions (``docs/WORKFLOWS.md`` §4, §5 and
§9 decision 2, slice 2; issue #829; ``services/loop/workflow_definitions.py``).

Negative first: a Viewer drafts nothing, a Manager and an API token never
activate, the Manager agent can never be handed ``change_workflow``, a
refused or altered version is a 409 with its reasons, and a built-in's name
is reserved. Then the path: the backend sets the version and the sha256, a
revision opens the next version, activating one retires the version it
replaces, and each change is audited. Nothing here changes how a task runs.
"""

from __future__ import annotations

import pytest
from config import settings
from models import AuditLog, WorkflowDefinition
from services.contracts import workflows
from services.management import manager_policy
from services.platform import api_tokens
from sod_helpers import _company, _person, auth_on  # noqa: F401 - an autouse fixture
from sqlmodel import select

GOOD = {
    "name": "acme.lean",
    "lifecycle": "work",
    "steps": [
        {"key": "produce", "type": "produce", "after": []},
        {"key": "verify", "type": "verify", "after": ["produce"]},
    ],
}
# ``verify`` missing: I1 refuses it.
NO_VERIFY = {**GOOD, "steps": [GOOD["steps"][0]]}


@pytest.fixture(autouse=True)
def table(sqlite_session, monkeypatch):
    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", True)
    WorkflowDefinition.__table__.create(sqlite_session.get_bind(), checkfirst=True)


def _people(session):
    company = _company(session)
    return company, {
        r: _person(session, company.id, r)[1] for r in ("Viewer", "Manager", "Owner")
    }


def _draft(client, company_id, headers, definition=GOOD):
    return client.post(
        f"/v1/companies/{company_id}/workflows",
        json={"definition": definition},
        headers=headers,
    )


def _audits(session, company_id, action):
    return session.exec(
        select(AuditLog).where(
            AuditLog.company_id == company_id, AuditLog.action == action
        )
    ).all()


def test_only_a_signed_in_owner_activates(sqlite_session, test_client):
    company, h = _people(sqlite_session)
    assert _draft(test_client, company.id, h["Viewer"]).status_code == 403
    draft = _draft(test_client, company.id, h["Manager"]).json()
    # A token minted by an Owner still carries no Owner's decision.
    creator = _person(sqlite_session, company.id, "Owner")[0]
    _, raw = api_tokens.create_token(
        sqlite_session, company.id, "ci", creator.email, [], role="Manager"
    )
    token = {"Authorization": f"Bearer {raw}"}
    # A Manager's token drafts, audited as the token, not as a person.
    by_token = _draft(test_client, company.id, token, {**GOOD, "name": "acme.token"})
    assert by_token.status_code == 201, by_token.text
    drafted = _audits(sqlite_session, company.id, "workflow_drafted")
    assert drafted[-1].agent_id.startswith("api-token:")
    for action in ("activate", "reject"):
        url = f"/v1/workflows/{draft['id']}/{action}"
        for headers in (h["Viewer"], h["Manager"], token):
            assert test_client.post(url, headers=headers).status_code == 403
        assert test_client.post(url).status_code == 401
    outsider = _person(sqlite_session, _company(sqlite_session).id, "Owner")[1]
    url = f"/v1/workflows/{draft['id']}"
    assert test_client.get(url, headers=outsider).status_code == 403
    assert test_client.post(url + "/activate", headers=outsider).status_code == 403
    assert sqlite_session.get(WorkflowDefinition, draft["id"]).status == "draft"


def test_the_manager_agent_can_never_be_handed_change_workflow():
    assert "change_workflow" in manager_policy.ALWAYS_ESCALATE
    with pytest.raises(manager_policy.PolicyError):
        manager_policy.validate({"rules": ["change_workflow"]})


def test_a_refused_draft_is_stored_with_its_reasons_and_never_activated(
    sqlite_session, test_client
):
    company, h = _people(sqlite_session)
    draft = _draft(test_client, company.id, h["Manager"], NO_VERIFY)
    assert draft.status_code == 201, draft.text
    body = draft.json()
    assert not body["valid"] and not body["can_activate"]
    refused = test_client.post(
        f"/v1/workflows/{body['id']}/activate", headers=h["Owner"]
    )
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["reason"] == "workflow_invalid"
    assert "required_missing" in {r["reason"] for r in detail["refusals"]}
    check = test_client.post(
        f"/v1/workflows/{body['id']}/validate", headers=h["Manager"]
    )
    assert check.status_code == 200 and not check.json()["valid"]


def test_an_altered_graph_is_refused_by_its_digest(sqlite_session, test_client):
    company, h = _people(sqlite_session)
    body = _draft(test_client, company.id, h["Manager"]).json()
    row = sqlite_session.get(WorkflowDefinition, body["id"])
    row.graph = {**row.graph, "limits": {"rework": 0}}
    sqlite_session.add(row)
    sqlite_session.commit()
    refused = test_client.post(f"/v1/workflows/{row.id}/activate", headers=h["Owner"])
    assert refused.status_code == 409
    assert refused.json()["detail"]["reason"] == "digest_mismatch"


@pytest.mark.parametrize(
    ("definition", "status", "reason"),
    [
        ({**GOOD, "name": "fabrique.default"}, 422, "name_reserved"),
        ({**GOOD, "name": "Not A Name"}, 422, "name_invalid"),
        ({**GOOD, "lifecycle": "whenever"}, 422, "lifecycle_invalid"),
        ({**GOOD, "pad": "x" * 70_000}, 413, "too_large"),
    ],
)
def test_a_definition_the_row_cannot_hold_is_refused(
    sqlite_session, test_client, definition, status, reason
):
    company, h = _people(sqlite_session)
    response = _draft(test_client, company.id, h["Manager"], definition)
    assert response.status_code == status
    assert response.json()["detail"]["reason"] == reason


def test_the_backend_sets_the_version_and_the_digest(sqlite_session, test_client):
    company, h = _people(sqlite_session)
    sent = {**GOOD, "version": 99}
    body = _draft(test_client, company.id, h["Manager"], sent).json()
    assert body["version"] == 1 and body["status"] == "draft"
    # run_tests is added back while delivery tests run (§3.1).
    assert [s["type"] for s in body["graph"]["steps"]] == [
        "produce",
        "run_tests",
        "verify",
    ]
    assert body["graph_sha256"] == workflows.definition_sha256(body["graph"])
    again = _draft(test_client, company.id, h["Manager"])
    assert again.status_code == 409
    assert again.json()["detail"]["reason"] == "name_taken"


def test_a_revision_opens_the_next_version_and_activation_retires_the_last(
    sqlite_session, test_client
):
    company, h = _people(sqlite_session)
    first = _draft(test_client, company.id, h["Manager"]).json()
    on = test_client.post(f"/v1/workflows/{first['id']}/activate", headers=h["Owner"])
    assert on.status_code == 200, on.text
    assert on.json()["status"] == "active"
    mismatch = {**GOOD, "name": "acme.other"}
    url = f"/v1/workflows/{first['id']}/revise"
    assert (
        test_client.post(url, json={"definition": mismatch}, headers=h["Manager"])
    ).status_code == 422
    second = test_client.post(url, json={"definition": GOOD}, headers=h["Manager"])
    assert second.status_code == 201, second.text
    second = second.json()
    assert second["version"] == 2 and second["supersedes_id"] == first["id"]
    test_client.post(f"/v1/workflows/{second['id']}/activate", headers=h["Owner"])
    listing = test_client.get(
        f"/v1/companies/{company.id}/workflows", headers=h["Viewer"]
    ).json()
    states = {v["version"]: v["status"] for v in listing["versions"]}
    assert states == {2: "active", 1: "retired"}
    assert {b["name"] for b in listing["builtins"]} >= {workflows.DEFAULT_NAME}
    assert listing["bindings_read"] is False
    [audit] = _audits(sqlite_session, company.id, "workflow_activated")[-1:]
    assert audit.result["replaced_version"] == 1
    assert audit.agent_id.startswith("human:")
    off = test_client.post(
        f"/v1/workflows/{second['id']}/deactivate", headers=h["Owner"]
    )
    assert off.status_code == 200 and off.json()["status"] == "retired"
    assert _audits(sqlite_session, company.id, "workflow_deactivated")
    again = test_client.post(
        f"/v1/workflows/{second['id']}/deactivate", headers=h["Owner"]
    )
    assert again.status_code == 409


def test_a_rejected_draft_is_closed(sqlite_session, test_client):
    company, h = _people(sqlite_session)
    body = _draft(test_client, company.id, h["Manager"]).json()
    url = f"/v1/workflows/{body['id']}"
    assert test_client.post(url + "/reject", headers=h["Owner"]).json()["status"] == (
        "rejected"
    )
    assert test_client.post(url + "/activate", headers=h["Owner"]).status_code == 409
    assert _audits(sqlite_session, company.id, "workflow_rejected")
    assert _audits(sqlite_session, company.id, "workflow_drafted")


def test_a_version_the_engine_cannot_run_yet_is_never_activated(
    sqlite_session, test_client
):
    """Slice 3: the worker runs an active work version, so the engine reads
    it first; a part it cannot run is named with the slice that brings it."""
    company, h = _people(sqlite_session)
    later = {**GOOD, "name": "acme.later", "limits": {"rework": 1}}
    body = _draft(test_client, company.id, h["Manager"], later).json()
    assert body["valid"] and not body["can_activate"]
    check = test_client.post(
        f"/v1/workflows/{body['id']}/validate", headers=h["Manager"]
    )
    engine = check.json()["engine"]
    assert engine["applies"] and not engine["runs"]
    assert [(r["reason"], r["slice"]) for r in engine["refusals"]] == [
        ("engine_limits", 5)
    ]
    refused = test_client.post(
        f"/v1/workflows/{body['id']}/activate", headers=h["Owner"]
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["reason"] == "engine_unsupported"


def test_two_names_never_run_the_same_task_kind(sqlite_session, test_client):
    company, h = _people(sqlite_session)
    first = _draft(test_client, company.id, h["Manager"]).json()
    second = _draft(test_client, company.id, h["Manager"], {**GOOD, "name": "acme.two"})
    url = "/v1/workflows/{}/activate"
    assert (
        test_client.post(url.format(first["id"]), headers=h["Owner"]).status_code == 200
    )
    refused = test_client.post(url.format(second.json()["id"]), headers=h["Owner"])
    assert refused.status_code == 409
    assert refused.json()["detail"]["reason"] == "kind_taken"
    # Another kind is free.
    tests_kind = {
        **GOOD,
        "name": "acme.tests",
        "applies_to": {"kind": "acceptance_tests"},
    }
    third = _draft(test_client, company.id, h["Manager"], tests_kind).json()
    assert (
        test_client.post(url.format(third["id"]), headers=h["Owner"]).status_code == 200
    )
