"""SCIM 2.0 provisioning (issue #717; RFC 7644 §3.3; ``docs/design/scim.md``).

Provisioning follows the sign-in's rules: only while the connection is
enabled with auto-join, only for an address in a domain the company proved
by DNS, never for an account that already exists, and always at the
connection's default role. A role the provider sends is ignored, so it can
never make anyone Owner. Reactivating gives the default role back, not the
role the person had. The address cannot be changed through SCIM; the
provider's ``externalId`` can, and is found by a filter."""

from __future__ import annotations

import pytest
from models import CompanyMember, User
from scim_world import (
    PATCH_SCHEMA,
    USER_SCHEMA,
    World,
    audits,
    body,
    configure,
    find,
    is_member,
    patch_active,
)
from sqlmodel import select
from sso_fake_idp import member


@pytest.fixture(autouse=True)
def _scim_env(monkeypatch):
    configure(monkeypatch)


def _new_user(email: str, **extra) -> bytes:
    return body(
        {
            "schemas": [USER_SCHEMA],
            "userName": email,
            "name": {"givenName": "New", "familyName": "Person"},
            "active": True,
            **extra,
        }
    )


def _role(session, company_id: int, user_id: int) -> str | None:
    row = session.exec(
        select(CompanyMember).where(
            CompanyMember.company_id == company_id, CompanyMember.user_id == user_id
        )
    ).first()
    return row.human_role if row else None


def test_a_post_creates_a_member_at_the_default_role_never_owner(
    sqlite_session, test_client
):
    world = World(sqlite_session, default_role="Manager")
    raw = _new_user(
        "New.Person@acme.test",
        externalId="idp-0001",
        roles=[{"value": "Owner", "primary": True}],
    )

    created = test_client.post(
        f"{world.base}/Users", content=raw, headers=world.headers
    )

    assert created.status_code == 201, created.text
    resource = created.json()
    assert resource["userName"] == "new.person@acme.test"
    assert resource["externalId"] == "idp-0001" and resource["active"] is True
    assert created.headers["location"].endswith(f"/Users/{resource['id']}")
    user = sqlite_session.exec(
        select(User).where(User.email == "new.person@acme.test")
    ).one()
    assert user.password_hash == ""  # SSO-only
    assert user.full_name == "New Person"
    assert _role(sqlite_session, world.company.id, user.id) == "Manager"
    (row,) = audits(sqlite_session, world.company.id, "scim_user_provisioned")
    assert row.result == {"human_role": "Manager"}
    by_external = test_client.get(
        f"{world.base}/Users",
        params={"filter": 'externalId eq "idp-0001"'},
        headers=world.headers,
    ).json()
    assert [u["id"] for u in by_external["Resources"]] == [resource["id"]]


def test_provisioning_needs_auto_join_on_an_enabled_connection(
    sqlite_session, test_client
):
    for overrides in ({"auto_join": False}, {"enabled": False}):
        world = World(sqlite_session, **overrides)
        refused = test_client.post(
            f"{world.base}/Users",
            content=_new_user("someone@acme.test"),
            headers=world.headers,
        )
        assert refused.status_code == 403, refused.text
        assert audits(sqlite_session, world.company.id, "scim_request_refused")
    assert (
        sqlite_session.exec(
            select(User).where(User.email == "someone@acme.test")
        ).first()
        is None
    )


def test_provisioning_needs_a_dns_verified_domain(sqlite_session, test_client):
    unverified = World(sqlite_session, verified=False)
    refused = test_client.post(
        f"{unverified.base}/Users",
        content=_new_user("someone@acme.test"),
        headers=unverified.headers,
    )
    assert refused.status_code == 400
    assert refused.json()["scimType"] == "invalidValue"
    world = World(sqlite_session)
    outside = test_client.post(
        f"{world.base}/Users",
        content=_new_user("someone@elsewhere.test"),
        headers=world.headers,
    )
    assert outside.status_code == 400


def test_an_existing_account_is_never_adopted(sqlite_session, test_client):
    world = World(sqlite_session)
    other = World(sqlite_session)
    taken, _ = member(sqlite_session, other.company.id, "Viewer")

    refused = test_client.post(
        f"{world.base}/Users", content=_new_user(taken.email), headers=world.headers
    )

    assert refused.status_code == 409
    assert refused.json()["scimType"] == "uniqueness"
    assert not is_member(sqlite_session, world.company.id, taken.id)


def test_reactivating_gives_the_default_role_back_not_the_old_one(
    sqlite_session, test_client
):
    world = World(sqlite_session)  # default role Viewer
    manager, _ = member(sqlite_session, world.company.id, "Manager")
    scim_id = find(test_client, world, manager.email)["id"]
    assert patch_active(test_client, world, scim_id, False).status_code == 200

    back = patch_active(test_client, world, scim_id, True)

    assert back.status_code == 200, back.text
    assert back.json()["active"] is True
    assert _role(sqlite_session, world.company.id, manager.id) == "Viewer"
    assert audits(sqlite_session, world.company.id, "scim_user_reactivated")


def test_reactivating_follows_the_provisioning_rules(sqlite_session, test_client):
    world = World(sqlite_session)
    person, _ = member(sqlite_session, world.company.id, "Viewer")
    scim_id = find(test_client, world, person.email)["id"]
    patch_active(test_client, world, scim_id, False)
    world.conn.auto_join = False
    sqlite_session.add(world.conn)
    sqlite_session.commit()

    refused = patch_active(test_client, world, scim_id, True)

    assert refused.status_code == 403
    assert not is_member(sqlite_session, world.company.id, person.id)


def test_a_person_an_owner_removed_is_not_brought_back_by_scim(
    sqlite_session, test_client
):
    world = World(sqlite_session)
    person, _ = member(sqlite_session, world.company.id, "Viewer")
    scim_id = find(test_client, world, person.email)["id"]
    removed = test_client.delete(
        f"/v1/company/{world.company.id}/members/{person.id}",
        headers=world.owner_headers,
    )
    assert removed.status_code == 204, removed.text

    # Okta's periodic PUT still says active.
    put = test_client.put(
        f"{world.base}/Users/{scim_id}",
        content=_new_user(person.email),
        headers=world.headers,
    )

    assert put.status_code == 409, put.text
    assert not is_member(sqlite_session, world.company.id, person.id)
    (row,) = audits(sqlite_session, world.company.id, "scim_request_refused")
    assert "Owner" in row.result["reason"]


def test_put_sets_the_external_id_and_cannot_change_the_address(
    sqlite_session, test_client
):
    world = World(sqlite_session)
    person, _ = member(sqlite_session, world.company.id, "Viewer")
    scim_id = find(test_client, world, person.email)["id"]
    url = f"{world.base}/Users/{scim_id}"

    put = test_client.put(
        url, content=_new_user(person.email, externalId="idp-7"), headers=world.headers
    )
    assert put.status_code == 200, put.text
    assert put.json()["externalId"] == "idp-7"
    assert audits(sqlite_session, world.company.id, "scim_user_updated")

    renamed = test_client.put(
        url, content=_new_user("other@acme.test"), headers=world.headers
    )
    assert renamed.status_code == 400 and renamed.json()["scimType"] == "mutability"
    patch = body(
        {
            "schemas": [PATCH_SCHEMA],
            "Operations": [
                {"op": "replace", "path": "externalId", "value": "idp-8"},
                {"op": "replace", "path": "userName", "value": "other@acme.test"},
            ],
        }
    )
    refused = test_client.patch(url, content=patch, headers=world.headers)
    assert refused.status_code == 400
    # A PATCH applies whole or not at all.
    assert find(test_client, world, person.email)["externalId"] == "idp-7"
    assert sqlite_session.get(User, person.id).email == person.email


def test_a_patch_ignores_attributes_it_does_not_manage(sqlite_session, test_client):
    world = World(sqlite_session)
    person, _ = member(sqlite_session, world.company.id, "Viewer")
    scim_id = find(test_client, world, person.email)["id"]
    patch = body(
        {
            "schemas": [PATCH_SCHEMA],
            "Operations": [
                {"op": "add", "path": "roles", "value": [{"value": "Owner"}]},
                {"op": "replace", "path": "displayName", "value": "Someone Else"},
            ],
        }
    )
    answer = test_client.patch(
        f"{world.base}/Users/{scim_id}", content=patch, headers=world.headers
    )
    assert answer.status_code == 200, answer.text
    assert _role(sqlite_session, world.company.id, person.id) == "Viewer"
