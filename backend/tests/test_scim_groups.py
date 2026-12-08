"""SCIM 2.0 Groups as resources, and discovery (issue #717; RFC 7643, RFC
7644; ``docs/design/scim.md``, Groups).

The threats proved here: G-E4 (a member that is not one of this
connection's Users refuses the whole request), G-S1 (another connection's
token or group id gets nothing), G-D1 (membership flooding is bounded),
G-I1 (a connection sees only its own groups) and G-T3 (a stale ``If-Match``
is a 412). What a group does to teams is ``test_scim_group_mapping.py``.
"""

from __future__ import annotations

import pytest
from models import ScimGroupMember
from scim_world import (
    GROUP_SCHEMA,
    USER_SCHEMA,
    World,
    audits,
    body,
    configure,
    patch_group,
    push_group,
    scim_id_of,
)
from services.platform import scim_group_protocol, scim_groups
from sqlmodel import select
from sso_fake_idp import member


@pytest.fixture(autouse=True)
def _scim_env(monkeypatch):
    configure(monkeypatch)


def _people(client, world: World, count: int) -> list[str]:
    ids = []
    for _ in range(count):
        user, _ = member(world.session, world.company.id, "Viewer")
        ids.append(scim_id_of(client, world, user.email))
    return ids


def _members(resource: dict) -> set[str]:
    return {m["value"] for m in resource.get("members", [])}


def test_a_group_is_created_read_listed_and_found_by_name(sqlite_session, test_client):
    world = World(sqlite_session)
    ana, bob = _people(test_client, world, 2)

    created = push_group(
        test_client, world, "Engineering", [ana, bob], externalId="g-1"
    )

    assert created.status_code == 201, created.text
    group = created.json()
    assert group["schemas"] == [GROUP_SCHEMA] and group["externalId"] == "g-1"
    assert _members(group) == {ana, bob}
    assert created.headers["etag"] == group["meta"]["version"]
    assert created.headers["location"].endswith(f"/Groups/{group['id']}")
    one = test_client.get(f"{world.base}/Groups/{group['id']}", headers=world.headers)
    assert one.status_code == 200 and _members(one.json()) == {ana, bob}
    found = test_client.get(
        f"{world.base}/Groups",
        params={"filter": 'displayName eq "engineering"'},
        headers=world.headers,
    ).json()
    assert found["totalResults"] == 1 and _members(found["Resources"][0]) == {ana, bob}
    lean = test_client.get(
        f"{world.base}/Groups",
        params={
            "filter": 'displayName eq "Engineering"',
            "excludedAttributes": "members",
        },
        headers=world.headers,
    ).json()
    assert "members" not in lean["Resources"][0]
    listing = test_client.get(f"{world.base}/Groups", headers=world.headers).json()
    assert listing["totalResults"] == 1 and "members" not in listing["Resources"][0]
    (row,) = audits(sqlite_session, world.company.id, "scim_group_created")
    assert row.agent_id == f"scim-token:{world.token.id}"
    assert len(row.details["request"]["sha256"]) == 64 and row.result["members"] == 2


def test_entra_and_okta_patches_add_remove_and_rename(sqlite_session, test_client):
    world = World(sqlite_session)
    ana, bob, cy = _people(test_client, world, 3)
    group = push_group(test_client, world, "Design", [ana]).json()

    entra = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "Add", "path": "members", "value": [{"value": bob}, {"value": cy}]},
        {"op": "Remove", "path": "members", "value": [{"value": ana}]},
    )
    assert entra.status_code == 200, entra.text
    assert _members(entra.json()) == {bob, cy}
    okta = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "remove", "path": f'members[value eq "{bob}"]'},
        {"op": "replace", "value": {"id": group["id"], "displayName": "Designers"}},
    )
    assert okta.status_code == 200, okta.text
    assert okta.json()["displayName"] == "Designers" and _members(okta.json()) == {cy}
    (renamed,) = [
        r
        for r in audits(sqlite_session, world.company.id, "scim_group_updated")
        if r.result.get("renamed_from")
    ]
    assert renamed.result["renamed_from"] == "Design"


def test_a_put_without_members_keeps_them_and_an_empty_list_empties(
    sqlite_session, test_client
):
    world = World(sqlite_session)
    (ana,) = _people(test_client, world, 1)
    group = push_group(test_client, world, "Ops", [ana]).json()
    url = f"{world.base}/Groups/{group['id']}"

    kept = test_client.put(
        url,
        content=body({"schemas": [GROUP_SCHEMA], "displayName": "Ops"}),
        headers=world.headers,
    )
    emptied = test_client.put(
        url,
        content=body({"schemas": [GROUP_SCHEMA], "displayName": "Ops", "members": []}),
        headers=world.headers,
    )

    assert kept.status_code == 200 and _members(kept.json()) == {ana}
    assert emptied.status_code == 200 and _members(emptied.json()) == set()


def test_a_member_from_elsewhere_refuses_the_whole_request(
    sqlite_session, test_client, monkeypatch
):
    """G-E4: another connection's User, a break-glass account or an unknown
    id; nothing is written and the refusal is audited."""
    world = World(sqlite_session)
    other = World(sqlite_session)
    (ana,) = _people(test_client, world, 1)
    (stranger,) = _people(test_client, other, 1)
    glass, _ = member(sqlite_session, world.company.id, "Owner", "glass@acme.test")
    glass_id = scim_id_of(test_client, world, glass.email)
    monkeypatch.setattr("config.settings.SSO_BREAK_GLASS_EMAILS", glass.email)

    for intruder in (stranger, glass_id, "0" * 32):
        refused = push_group(test_client, world, f"G-{intruder[:4]}", [ana, intruder])
        assert refused.status_code == 400, refused.text
        assert refused.json()["scimType"] == "invalidValue"

    group = push_group(test_client, world, "Real", [ana]).json()
    patched = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "add", "path": "members", "value": [{"value": stranger}]},
    )
    assert patched.status_code == 400
    rows = sqlite_session.exec(select(ScimGroupMember)).all()
    assert len(rows) == 1  # only ana in "Real"
    assert audits(sqlite_session, world.company.id, "scim_request_refused")


def test_another_connection_never_reaches_a_group(sqlite_session, test_client):
    """G-S1 and G-I1."""
    world = World(sqlite_session)
    other = World(sqlite_session)
    group = push_group(test_client, world, "Finance").json()
    push_group(test_client, other, "Theirs")

    with_other_token = test_client.get(
        f"{world.base}/Groups/{group['id']}", headers=other.headers
    )
    under_other_path = test_client.get(
        f"{other.base}/Groups/{group['id']}", headers=other.headers
    )
    listing = test_client.get(f"{world.base}/Groups", headers=world.headers).json()

    assert with_other_token.status_code == 401
    assert under_other_path.status_code == 404
    assert [g["displayName"] for g in listing["Resources"]] == ["Finance"]


def test_membership_flooding_is_bounded(sqlite_session, test_client, monkeypatch):
    """G-D1: members per group, groups per connection, nested groups,
    operations per PATCH."""
    world = World(sqlite_session)
    ana, bob, cy = _people(test_client, world, 3)
    monkeypatch.setattr(scim_group_protocol, "MAX_GROUP_MEMBERS", 2)
    monkeypatch.setattr(scim_groups, "MAX_GROUPS", 1)

    too_many = push_group(test_client, world, "Big", [ana, bob, cy])
    first = push_group(test_client, world, "Small", [ana])
    second = push_group(test_client, world, "Another")
    grown = patch_group(
        test_client,
        world,
        first.json()["id"],
        {"op": "add", "path": "members", "value": [{"value": bob}, {"value": cy}]},
    )
    nested = test_client.put(
        f"{world.base}/Groups/{first.json()['id']}",
        content=body(
            {
                "schemas": [GROUP_SCHEMA],
                "displayName": "Small",
                "members": [{"value": first.json()["id"], "type": "Group"}],
            }
        ),
        headers=world.headers,
    )
    flood = patch_group(
        test_client,
        world,
        first.json()["id"],
        *[{"op": "add", "path": "members", "value": [{"value": ana}]}] * 51,
    )

    assert too_many.status_code == 400 and first.status_code == 201
    assert second.status_code == 400 and "at most 1 groups" in second.json()["detail"]
    assert grown.status_code == 400 and nested.status_code == 400
    assert flood.status_code == 400 and flood.json()["scimType"] == "tooMany"


def test_names_are_unique_and_a_stale_if_match_is_refused(sqlite_session, test_client):
    """G-T3 and RFC 7643 §4.2 (displayName not case-exact)."""
    world = World(sqlite_session)
    (ana,) = _people(test_client, world, 1)
    group = push_group(test_client, world, "Legal").json()

    duplicate = push_group(test_client, world, "LEGAL")
    current = group["meta"]["version"]
    changed = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "add", "path": "members", "value": [{"value": ana}]},
        **{"If-Match": current},
    )
    stale = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "remove", "path": "members"},
        **{"If-Match": current},
    )

    assert duplicate.status_code == 409 and duplicate.json()["scimType"] == "uniqueness"
    assert changed.status_code == 200 and changed.headers["etag"] != current
    assert stale.status_code == 412


def test_delete_forgets_the_group_and_a_deleted_user_leaves_every_group(
    sqlite_session, test_client
):
    world = World(sqlite_session)
    ana, bob = _people(test_client, world, 2)
    first = push_group(test_client, world, "One", [ana, bob]).json()
    second = push_group(test_client, world, "Two", [ana]).json()

    gone = test_client.delete(
        f"{world.base}/Groups/{first['id']}", headers=world.headers
    )
    user_gone = test_client.delete(f"{world.base}/Users/{ana}", headers=world.headers)

    assert gone.status_code == 204 and user_gone.status_code == 204
    assert (
        test_client.get(
            f"{world.base}/Groups/{first['id']}", headers=world.headers
        ).status_code
        == 404
    )
    left = test_client.get(f"{world.base}/Groups/{second['id']}", headers=world.headers)
    assert _members(left.json()) == set()
    (deleted,) = audits(sqlite_session, world.company.id, "scim_group_deleted")
    assert deleted.result["members"] == 2


def test_discovery_describes_only_what_is_read(sqlite_session, test_client):
    world = World(sqlite_session)

    schemas = test_client.get(f"{world.base}/Schemas", headers=world.headers)
    user = test_client.get(f"{world.base}/Schemas/{USER_SCHEMA}", headers=world.headers)
    types = test_client.get(f"{world.base}/ResourceTypes", headers=world.headers)
    group = test_client.get(f"{world.base}/ResourceTypes/Group", headers=world.headers)
    missing = test_client.get(
        f"{world.base}/ResourceTypes/Device", headers=world.headers
    )
    anonymous = test_client.get(f"{world.base}/Schemas")

    assert schemas.status_code == 200
    assert schemas.headers["content-type"].startswith("application/scim+json")
    assert {s["id"] for s in schemas.json()["Resources"]} == {USER_SCHEMA, GROUP_SCHEMA}
    names = {a["name"] for a in user.json()["attributes"]}
    assert "userName" in names and not names & {"roles", "groups", "entitlements"}
    assert {t["endpoint"] for t in types.json()["Resources"]} == {"/Users", "/Groups"}
    assert group.json()["schema"] == GROUP_SCHEMA
    assert group.json()["meta"]["location"].endswith(
        f"/v1/scim/v2/{world.conn.id}/ResourceTypes/Group"
    )
    assert missing.status_code == 404 and anonymous.status_code == 401


def test_the_patch_parser_applies_operations_in_order():
    state = scim_group_protocol.GroupState("Eng", None, frozenset({"a"}))
    after, ignored = scim_group_protocol.apply_patch(
        state,
        {
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [
                {"op": "replace", "path": "members", "value": [{"value": "b"}]},
                {"op": "add", "path": "members", "value": {"value": "c"}},
                {"op": "add", "path": "externalId", "value": "x-1"},
                {"op": "replace", "path": "urn:example:owner", "value": "z"},
            ],
        },
    )
    assert after.members == frozenset({"b", "c"}) and after.external_id == "x-1"
    assert ignored == ["urn:example:owner"]
    with pytest.raises(scim_group_protocol.ScimError):
        scim_group_protocol.apply_patch(
            state,
            {
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [{"op": "remove", "path": "displayName"}],
            },
        )
