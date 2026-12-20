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
from models import AuditLog, WorkflowBinding, WorkflowDefinition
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
    for model in (WorkflowDefinition, WorkflowBinding):
        model.__table__.create(sqlite_session.get_bind(), checkfirst=True)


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
    assert listing["bindings_read"] is True and listing["bindings"] == []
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
    later = {**GOOD, "name": "acme.later"}
    console = {**GOOD["steps"][0], "config": {"producer": "console"}}
    later["steps"] = [console, GOOD["steps"][1]]
    body = _draft(test_client, company.id, h["Manager"], later).json()
    assert body["valid"] and not body["can_activate"]
    check = test_client.post(
        f"/v1/workflows/{body['id']}/validate", headers=h["Manager"]
    )
    engine = check.json()["engine"]
    assert engine["applies"] and not engine["runs"]
    assert [(r["reason"], r["slice"]) for r in engine["refusals"]] == [
        ("engine_config", 9)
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


# -- custom board columns, as views only (slice 4, §3.5 and I11) ------------


def _board(session):
    from models import BacklogItem, Sprint

    company, h = _people(session)
    sprint = Sprint(company_id=company.id, sprint_name="Columns")
    session.add(sprint)
    session.commit()
    item = BacklogItem(sprint_id=sprint.id, title="A card", status="in_review")
    session.add(item)
    session.commit()
    return company, h, sprint, item


def _column(client, company_id, headers, status="in_review", label="Design review"):
    return client.post(
        f"/v1/companies/{company_id}/board_columns",
        json={"status": status, "label": label},
        headers=headers,
    )


def test_a_viewer_reads_columns_and_only_a_manager_edits_them(
    sqlite_session, test_client
):
    company, h, _, _ = _board(sqlite_session)
    url = f"/v1/companies/{company.id}/board_columns"
    assert _column(test_client, company.id, h["Viewer"]).status_code == 403
    for status, label in (("shipped", "X"), ("todo", "   "), ("todo", "x" * 61)):
        bad = _column(test_client, company.id, h["Manager"], status, label)
        assert bad.status_code == 422, bad.text
    made = _column(test_client, company.id, h["Manager"])
    assert made.status_code == 201, made.text
    listed = test_client.get(url, headers=h["Viewer"]).json()
    assert [c["label"] for c in listed["columns"]] == ["Design review"]
    assert listed["statuses"][2] == "in_review"
    column_url = f"/v1/board_columns/{made.json()['id']}"
    assert (
        test_client.patch(column_url, json={"label": "QA"}, headers=h["Viewer"])
    ).status_code == 403
    outsider = _person(sqlite_session, _company(sqlite_session).id, "Owner")[1]
    assert test_client.get(url, headers=outsider).status_code == 403
    assert test_client.delete(column_url, headers=outsider).status_code == 403
    assert _audits(sqlite_session, company.id, "board_column_added")


def test_with_no_column_the_board_is_todays(sqlite_session, test_client):
    _, h, sprint, _ = _board(sqlite_session)
    board = test_client.get(f"/v1/sprints/{sprint.id}/board", headers=h["Viewer"])
    assert set(board.json()) == {"sprint", "columns", "total"}


def test_a_move_within_one_status_changes_nothing_but_the_view(
    sqlite_session, test_client
):
    from models import BacklogItem, TaskEvent

    company, h, sprint, item = _board(sqlite_session)
    design = _column(test_client, company.id, h["Manager"]).json()
    ready = _column(test_client, company.id, h["Manager"], "todo", "Ready").json()
    before = (item.status, item.updated_at)
    place = f"/v1/tasks/{item.id}/board_column"
    assert (
        test_client.post(place, json={"board_column_id": design["id"]})
    ).status_code == 401
    moved = test_client.post(
        place, json={"board_column_id": design["id"]}, headers=h["Manager"]
    )
    assert moved.status_code == 200, moved.text
    sqlite_session.expire_all()
    row = sqlite_session.get(BacklogItem, item.id)
    assert (row.status, row.updated_at) == before
    assert row.board_column_id == design["id"]
    assert not sqlite_session.exec(
        select(TaskEvent).where(TaskEvent.task_id == item.id)
    ).all()
    board = test_client.get(f"/v1/sprints/{sprint.id}/board", headers=h["Viewer"])
    assert board.json()["placements"] == {str(item.id): design["id"]}
    assert [c["id"] for c in board.json()["board_columns"]] == [
        ready["id"],
        design["id"],
    ]
    # A column of another status is a status move, never a placement.
    across = test_client.post(
        place, json={"board_column_id": ready["id"]}, headers=h["Manager"]
    )
    assert across.status_code == 409
    assert across.json()["detail"]["reason"] == "status_mismatch"
    other = _column(test_client, _company(sqlite_session).id, h["Manager"])
    assert other.status_code == 403


def test_a_status_change_returns_the_card_to_its_status_column(
    sqlite_session, test_client
):
    from models import BacklogItem
    from services.tasks import task_events

    company, h, sprint, item = _board(sqlite_session)
    design = _column(test_client, company.id, h["Manager"]).json()
    test_client.post(
        f"/v1/tasks/{item.id}/board_column",
        json={"board_column_id": design["id"]},
        headers=h["Manager"],
    )
    sqlite_session.expire_all()
    row = sqlite_session.get(BacklogItem, item.id)
    # A same-status event keeps the placement; a status change clears it.
    task_events.record(sqlite_session, row, "moved", "system", status="in_review")
    assert row.board_column_id == design["id"]
    task_events.record(sqlite_session, row, "moved", "system", status="done")
    sqlite_session.commit()
    assert row.board_column_id is None
    board = test_client.get(f"/v1/sprints/{sprint.id}/board", headers=h["Viewer"])
    assert board.json()["placements"] == {}


def test_columns_reorder_and_removing_one_returns_its_cards(
    sqlite_session, test_client
):
    from models import BacklogItem

    company, h, _, item = _board(sqlite_session)
    first = _column(test_client, company.id, h["Manager"], label="First").json()
    second = _column(test_client, company.id, h["Manager"], label="Second").json()
    moved = test_client.patch(
        f"/v1/board_columns/{second['id']}", json={"position": 0}, headers=h["Manager"]
    )
    assert moved.json()["position"] == 0
    url = f"/v1/companies/{company.id}/board_columns"
    listed = test_client.get(url, headers=h["Viewer"]).json()["columns"]
    assert [c["label"] for c in listed] == ["Second", "First"]
    test_client.post(
        f"/v1/tasks/{item.id}/board_column",
        json={"board_column_id": first["id"]},
        headers=h["Manager"],
    )
    gone = test_client.delete(f"/v1/board_columns/{first['id']}", headers=h["Manager"])
    assert gone.json() == {"id": first["id"], "cards_returned": 1}
    sqlite_session.expire_all()
    assert sqlite_session.get(BacklogItem, item.id).board_column_id is None
    assert _audits(sqlite_session, company.id, "board_column_removed")


def test_the_loop_never_reads_a_column():
    # I11: only the columns' own module, the event writer that clears a
    # placement and the binding resolution (slice 5, which reads the column
    # the claim left) name it; the worker, gates and readers read the status.
    from pathlib import Path

    services = Path(__file__).resolve().parents[1] / "app" / "services"
    allowed = {
        "loop/board_columns.py",
        "loop/workflow_bindings.py",
        "tasks/task_events.py",
    }
    readers = {
        str(path.relative_to(services))
        for path in services.rglob("*.py")
        if "board_column" in path.read_text(encoding="utf-8")
    }
    assert readers <= allowed, readers - allowed


# --- bindings (slice 5) -------------------------------------------------------


def _bind(client, company_id, headers, **body):
    return client.post(
        f"/v1/companies/{company_id}/workflow_bindings",
        json={"workflow_name": "acme.lean", **body},
        headers=headers,
    )


def test_only_a_signed_in_owner_binds_and_unbinds(sqlite_session, test_client):
    company, h, _, _ = _board(sqlite_session)
    draft = _draft(test_client, company.id, h["Manager"]).json()
    creator = _person(sqlite_session, company.id, "Owner")[0]
    _, raw = api_tokens.create_token(
        sqlite_session, company.id, "ci", creator.email, [], role="Manager"
    )
    for headers in (h["Viewer"], h["Manager"], {"Authorization": f"Bearer {raw}"}):
        assert _bind(test_client, company.id, headers).status_code == 403
    # A binding may precede the first activation: it is not in force yet.
    made = _bind(test_client, company.id, h["Owner"])
    assert made.status_code == 201, made.text
    assert made.json()["in_force"] is False
    test_client.post(f"/v1/workflows/{draft['id']}/activate", headers=h["Owner"])
    listed = test_client.get(
        f"/v1/companies/{company.id}/workflow_bindings", headers=h["Viewer"]
    ).json()
    assert [(b["workflow_name"], b["in_force"]) for b in listed["bindings"]] == [
        ("acme.lean", True)
    ]
    assert listed["points"] == ["todo", "done", "sprint_close"]
    url = f"/v1/workflow_bindings/{made.json()['id']}"
    assert test_client.delete(url, headers=h["Manager"]).status_code == 403
    assert test_client.delete(url, headers=h["Owner"]).status_code == 200
    assert _audits(sqlite_session, company.id, "workflow_bound")
    assert _audits(sqlite_session, company.id, "workflow_unbound")


def test_a_binding_names_only_a_todo_column_and_a_fitting_kind(
    sqlite_session, test_client
):
    company, h, _, _ = _board(sqlite_session)
    _draft(test_client, company.id, h["Manager"])
    tests_only = {**GOOD, "name": "acme.tests", "applies_to": {"kind": "chore"}}
    _draft(test_client, company.id, h["Manager"], tests_only)
    columns = {
        s: _column(test_client, company.id, h["Manager"], s, s).json()["id"]
        for s in ("todo", "done", "in_review")
    }

    def reason(**body):
        answer = _bind(test_client, company.id, h["Owner"], **body)
        return answer.status_code, answer.json()["detail"]["reason"]

    assert reason(board_column_id=columns["in_review"]) == (409, "column_not_todo")
    assert reason(board_column_id=columns["done"]) == (409, "column_not_todo")
    assert reason(board_column_id=columns["done"], point="done") == (
        409,
        "column_not_landing",
    )
    assert reason(point="sprint_close") == (409, "lifecycle_mismatch")
    assert reason(workflow_name="acme.none") == (404, "workflow_not_found")
    # QA's test-writing kind takes only a workflow for that kind.
    assert reason(kind="acceptance_tests") == (409, "binding_kind_mismatch")
    assert reason(workflow_name="acme.tests") == (409, "binding_kind_mismatch")
    ok = _bind(
        test_client,
        company.id,
        h["Owner"],
        board_column_id=columns["todo"],
        kind="chore",
        workflow_name="acme.tests",
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["column_label"] == "todo"
    assert reason(
        board_column_id=columns["todo"], kind="chore", workflow_name="acme.tests"
    ) == (409, "binding_taken")


def test_a_bound_column_and_a_bound_workflow_cannot_be_removed(
    sqlite_session, test_client
):
    company, h, _, _ = _board(sqlite_session)
    draft = _draft(test_client, company.id, h["Manager"]).json()
    on = test_client.post(f"/v1/workflows/{draft['id']}/activate", headers=h["Owner"])
    assert on.status_code == 200, on.text
    column = _column(test_client, company.id, h["Manager"], "todo", "Ready").json()
    bound = _bind(test_client, company.id, h["Owner"], board_column_id=column["id"])
    gone = test_client.delete(f"/v1/board_columns/{column['id']}", headers=h["Manager"])
    assert gone.status_code == 409
    assert gone.json()["detail"]["reason"] == "column_bound"
    off = test_client.post(
        f"/v1/workflows/{draft['id']}/deactivate", headers=h["Owner"]
    )
    assert off.status_code == 409
    assert off.json()["detail"]["reason"] == "workflow_bound"
    # A revision that no longer fits the binding's kind is not activated.
    revised = test_client.post(
        f"/v1/workflows/{draft['id']}/revise",
        json={"definition": {**GOOD, "applies_to": {"kind": "chore"}}},
        headers=h["Manager"],
    ).json()
    clash = test_client.post(
        f"/v1/workflows/{revised['id']}/activate", headers=h["Owner"]
    )
    assert clash.json()["detail"]["reason"] == "binding_kind_mismatch"
    test_client.delete(
        f"/v1/workflow_bindings/{bound.json()['id']}", headers=h["Owner"]
    )
    assert (
        test_client.delete(
            f"/v1/board_columns/{column['id']}", headers=h["Manager"]
        ).status_code
        == 200
    )


def test_a_bound_name_takes_no_part_in_kind_taken_until_unbound(
    sqlite_session, test_client
):
    company, h, _, _ = _board(sqlite_session)
    first = _draft(test_client, company.id, h["Manager"]).json()
    second = _draft(
        test_client, company.id, h["Manager"], {**GOOD, "name": "acme.other"}
    ).json()
    test_client.post(f"/v1/workflows/{first['id']}/activate", headers=h["Owner"])
    bound = _bind(test_client, company.id, h["Owner"]).json()
    on = test_client.post(f"/v1/workflows/{second['id']}/activate", headers=h["Owner"])
    assert on.status_code == 200, on.text
    # Unbound, acme.lean would apply to every kind acme.other already covers.
    off = test_client.delete(f"/v1/workflow_bindings/{bound['id']}", headers=h["Owner"])
    assert off.status_code == 409
    assert off.json()["detail"]["reason"] == "kind_taken"


def test_an_activation_records_what_it_replaced_and_an_owner_may_overrule(
    sqlite_session, test_client
):
    company, h = _people(sqlite_session)
    first = _draft(test_client, company.id, h["Manager"]).json()
    test_client.post(f"/v1/workflows/{first['id']}/activate", headers=h["Owner"])
    url = f"/v1/workflows/{first['id']}/revise"
    second = test_client.post(url, json={"definition": GOOD}, headers=h["Manager"])
    second_id = second.json()["id"]
    on = test_client.post(f"/v1/workflows/{second_id}/activate", headers=h["Owner"])
    body = on.json()
    assert body["replaced_id"] == first["id"] and body["result"] is None
    assert body["baseline"]["tasks"] == 0 and body["baseline"]["sprint_ids"] == []
    # A version the numbers reverted is the Owner's to activate again.
    row = sqlite_session.get(WorkflowDefinition, first["id"])
    row.status = "reverted"
    sqlite_session.add(row)
    sqlite_session.commit()
    again = test_client.post(
        f"/v1/workflows/{first['id']}/activate", headers=h["Owner"]
    )
    assert again.status_code == 200 and again.json()["replaced_id"] == second_id
