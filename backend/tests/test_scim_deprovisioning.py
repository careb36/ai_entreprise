"""SCIM 2.0 deprovisioning (issue #717; RFC 7644; ``docs/design/scim.md``).

A provider that deactivates (``active: false``) or deletes a User ends the
person's access to that company at once: the membership and its teams go,
every API token they created there is revoked and every browser session
they hold ends, with one audit row naming the SCIM token and the request as
the platform observed it (the sha256 of the bytes received, never the
body). A second deactivation changes nothing. The company's last Owner is
never deactivated. A token works only under its own connection's path, and
a connection sees only its company's people, never a break-glass account.
Tokens are minted at run time, never written in the test."""

from __future__ import annotations

import hashlib
import secrets

import pytest
from config import settings
from models import ApiToken, ScimToken, SessionFamily
from scim_world import (
    PATCH_SCHEMA,
    World,
    audits,
    body,
    configure,
    find,
    is_member,
    patch_active,
)
from services.platform import api_tokens, scim_tokens, sessions
from sqlmodel import select
from sso_fake_idp import member


@pytest.fixture(autouse=True)
def _scim_env(monkeypatch):
    configure(monkeypatch)


def test_deactivating_a_user_ends_their_access_in_one_audited_commit(
    sqlite_session, test_client
):
    world = World(sqlite_session)
    alice, _ = member(sqlite_session, world.company.id, "Manager")
    family = sessions.start(sqlite_session, alice.id, "sso").family
    token, _ = api_tokens.create_token(
        sqlite_session,
        world.company.id,
        "ci",
        created_by=alice.email,
        created_by_user_id=alice.id,
    )
    found = find(test_client, world, alice.email)
    assert found["active"] is True and found["userName"] == alice.email
    assert found["id"] != str(alice.id)  # an opaque id, never the account's

    # Entra's shape: "Replace" and the boolean as a string.
    raw = body(
        {
            "schemas": [PATCH_SCHEMA],
            "Operations": [{"op": "Replace", "path": "active", "value": "False"}],
        }
    )
    answer = test_client.patch(
        f"{world.base}/Users/{found['id']}", content=raw, headers=world.headers
    )

    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"].startswith("application/scim+json")
    assert answer.json()["active"] is False
    assert not is_member(sqlite_session, world.company.id, alice.id)
    sqlite_session.expire_all()
    assert sqlite_session.get(SessionFamily, family.id).revoked_reason == (
        "scim_deprovisioned"
    )
    assert sqlite_session.get(ApiToken, token.id).revoked_at is not None
    (row,) = audits(sqlite_session, world.company.id, "scim_user_deactivated")
    assert row.agent_id == f"scim-token:{world.token.id}"
    observed = row.details["request"]
    assert observed["sha256"] == hashlib.sha256(raw).hexdigest()
    assert observed["bytes"] == len(raw) and observed["method"] == "PATCH"
    assert "Operations" not in str(row.details)  # the body is not kept
    assert row.result["human_role"] == "Manager"
    assert row.result["sessions_ended"] == 1
    assert row.result["api_tokens_revoked"] == [token.id]

    # Idempotent: the same request again changes and records nothing.
    again = test_client.patch(
        f"{world.base}/Users/{found['id']}", content=raw, headers=world.headers
    )
    assert again.status_code == 200 and again.json()["active"] is False
    assert len(audits(sqlite_session, world.company.id, "scim_user_deactivated")) == 1
    # The provider still sees the person, inactive.
    assert find(test_client, world, alice.email)["active"] is False


def test_okta_style_patch_without_a_path_deactivates(sqlite_session, test_client):
    world = World(sqlite_session)
    bob, _ = member(sqlite_session, world.company.id, "Viewer")
    found = find(test_client, world, bob.email)
    raw = body(
        {
            "schemas": [PATCH_SCHEMA],
            "Operations": [{"op": "replace", "value": {"active": False}}],
        }
    )
    answer = test_client.patch(
        f"{world.base}/Users/{found['id']}", content=raw, headers=world.headers
    )
    assert answer.status_code == 200, answer.text
    assert not is_member(sqlite_session, world.company.id, bob.id)


def test_delete_deprovisions_and_forgets_the_resource(sqlite_session, test_client):
    world = World(sqlite_session)
    carol, _ = member(sqlite_session, world.company.id, "Viewer")
    sessions.start(sqlite_session, carol.id, "password")
    scim_id = find(test_client, world, carol.email)["id"]

    deleted = test_client.delete(f"{world.base}/Users/{scim_id}", headers=world.headers)

    assert deleted.status_code == 204
    assert not is_member(sqlite_session, world.company.id, carol.id)
    gone = test_client.get(f"{world.base}/Users/{scim_id}", headers=world.headers)
    assert gone.status_code == 404
    assert gone.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
    (row,) = audits(sqlite_session, world.company.id, "scim_user_deleted")
    assert row.result["sessions_ended"] == 1
    # The account stays: it may belong to other companies.
    assert sqlite_session.get(type(carol), carol.id) is not None


def test_the_last_owner_is_never_deactivated(sqlite_session, test_client):
    world = World(sqlite_session)
    scim_id = find(test_client, world, world.owner.email)["id"]

    refused = patch_active(test_client, world, scim_id, False)

    assert refused.status_code == 409, refused.text
    assert is_member(sqlite_session, world.company.id, world.owner.id)
    (row,) = audits(sqlite_session, world.company.id, "scim_request_refused")
    assert row.result["status"] == 409
    deleted = test_client.delete(f"{world.base}/Users/{scim_id}", headers=world.headers)
    assert deleted.status_code == 409
    # Refusals are recorded once an hour per person and reason.
    assert len(audits(sqlite_session, world.company.id, "scim_request_refused")) == 1


def test_an_owner_who_is_not_the_last_can_be_deactivated(sqlite_session, test_client):
    world = World(sqlite_session)
    second, _ = member(sqlite_session, world.company.id, "Owner")
    scim_id = find(test_client, world, second.email)["id"]
    assert patch_active(test_client, world, scim_id, False).status_code == 200
    assert not is_member(sqlite_session, world.company.id, second.id)


def test_a_request_without_this_connections_token_is_refused(
    sqlite_session, test_client
):
    world = World(sqlite_session)
    other = World(sqlite_session)
    dave, _ = member(sqlite_session, world.company.id, "Viewer")
    url = f"{world.base}/Users"

    for headers in (
        {},
        {"Authorization": "Bearer " + scim_tokens.PREFIX + secrets.token_urlsafe(32)},
        world.owner_headers,  # a person's access token is not a SCIM token
        other.headers,  # another connection's live token
    ):
        refused = test_client.get(url, headers=headers)
        assert refused.status_code == 401, refused.text
        assert refused.headers["www-authenticate"] == "Bearer"
        assert refused.json()["status"] == "401"
    assert is_member(sqlite_session, world.company.id, dave.id)
    # One audit row an hour, in the attacked connection's company.
    (row,) = audits(sqlite_session, world.company.id, scim_tokens.AUTH_REFUSED_ACTION)
    assert row.result["outcome"] == "refused"
    # An unknown connection answers alike.
    unknown = test_client.get("/v1/scim/v2/999999/Users", headers=world.headers)
    assert unknown.status_code == 401


def test_a_connection_never_sees_another_companys_people(sqlite_session, test_client):
    world = World(sqlite_session)
    other = World(sqlite_session)
    stranger, _ = member(sqlite_session, other.company.id, "Viewer")
    stranger_id = find(test_client, other, stranger.email)["id"]

    by_name = test_client.get(
        f"{world.base}/Users",
        params={"filter": f'userName eq "{stranger.email}"'},
        headers=world.headers,
    )
    assert by_name.json()["totalResults"] == 0
    by_id = test_client.get(f"{world.base}/Users/{stranger_id}", headers=world.headers)
    assert by_id.status_code == 404
    assert patch_active(test_client, world, stranger_id, False).status_code == 404
    assert is_member(sqlite_session, other.company.id, stranger.id)


def test_a_break_glass_account_is_out_of_reach(
    sqlite_session, test_client, monkeypatch
):
    world = World(sqlite_session)
    monkeypatch.setattr(settings, "SSO_BREAK_GLASS_EMAILS", world.owner.email)
    listed = test_client.get(f"{world.base}/Users", headers=world.headers).json()
    assert world.owner.email not in {u["userName"] for u in listed["Resources"]}
    by_name = test_client.get(
        f"{world.base}/Users",
        params={"filter": f'userName eq "{world.owner.email}"'},
        headers=world.headers,
    )
    assert by_name.json()["totalResults"] == 0


def test_a_member_outside_the_connections_domains_is_not_visible(
    sqlite_session, test_client
):
    world = World(sqlite_session)
    guest, _ = member(
        sqlite_session, world.company.id, "Viewer", email="guest@elsewhere.test"
    )
    listed = test_client.get(f"{world.base}/Users", headers=world.headers).json()
    assert guest.email not in {u["userName"] for u in listed["Resources"]}


def test_a_stale_if_match_is_refused(sqlite_session, test_client):
    world = World(sqlite_session)
    erin, _ = member(sqlite_session, world.company.id, "Viewer")
    found = find(test_client, world, erin.email)
    current = found["meta"]["version"]

    stale = patch_active(
        test_client, world, found["id"], False, **{"If-Match": 'W/"0"'}
    )
    assert stale.status_code == 412
    assert is_member(sqlite_session, world.company.id, erin.id)
    fresh = patch_active(
        test_client, world, found["id"], False, **{"If-Match": current}
    )
    assert fresh.status_code == 200
    assert fresh.headers["etag"] != current


def test_listing_pages_and_the_service_provider_config(sqlite_session, test_client):
    world = World(sqlite_session)
    for _ in range(3):
        member(sqlite_session, world.company.id, "Viewer")
    page = test_client.get(
        f"{world.base}/Users",
        params={"startIndex": 2, "count": 2},
        headers=world.headers,
    ).json()
    assert page["totalResults"] == 4 and page["startIndex"] == 2
    assert page["itemsPerPage"] == 2
    bad = test_client.get(
        f"{world.base}/Users", params={"filter": 'title co "x"'}, headers=world.headers
    )
    assert bad.status_code == 400 and bad.json()["scimType"] == "invalidFilter"
    config = test_client.get(
        f"{world.base}/ServiceProviderConfig", headers=world.headers
    )
    assert config.status_code == 200 and config.json()["patch"]["supported"] is True


def test_an_oversized_body_is_refused_before_it_is_read(sqlite_session, test_client):
    world = World(sqlite_session)
    frank, _ = member(sqlite_session, world.company.id, "Viewer")
    scim_id = find(test_client, world, frank.email)["id"]
    huge = b"{" + b" " * (70 * 1024) + b"}"
    answer = test_client.patch(
        f"{world.base}/Users/{scim_id}", content=huge, headers=world.headers
    )
    assert answer.status_code == 413
    assert is_member(sqlite_session, world.company.id, frank.id)


def test_owner_issues_rotates_and_revokes_the_token(sqlite_session, test_client):
    world = World(sqlite_session)
    url = f"/v1/companies/{world.company.id}/sso/scim"
    shown = test_client.get(url, headers=world.owner_headers).json()
    assert shown["base_url"].endswith(world.base)
    assert "value" not in shown and shown["token"]["id"] == world.token.id

    issued = test_client.post(f"{url}/token", headers=world.owner_headers)
    assert issued.status_code == 200, issued.text
    assert issued.headers["cache-control"] == "no-store"
    value = issued.json()["value"]
    assert value.startswith(scim_tokens.PREFIX)
    stored = sqlite_session.exec(select(ScimToken)).all()
    assert value not in {t.token_hash for t in stored}  # only the hash is kept
    # Rotation: the old token stops at once, the new one works.
    old = test_client.get(f"{world.base}/Users", headers=world.headers)
    assert old.status_code == 401
    new = {"Authorization": f"Bearer {value}"}
    assert test_client.get(f"{world.base}/Users", headers=new).status_code == 200

    assert (
        test_client.delete(f"{url}/token", headers=world.owner_headers).status_code
        == 204
    )
    assert test_client.get(f"{world.base}/Users", headers=new).status_code == 401
    actions = [
        r.action for r in audits(sqlite_session, world.company.id, "scim_token_issued")
    ]
    assert len(actions) == 2
    assert audits(sqlite_session, world.company.id, "scim_token_revoked")


def test_only_an_owner_issues_and_requiring_sso_needs_an_sso_session(
    sqlite_session, test_client
):
    world = World(sqlite_session, require_sso=True)
    url = f"/v1/companies/{world.company.id}/sso/scim/token"
    _, manager = member(sqlite_session, world.company.id, "Manager")
    assert test_client.post(url, headers=manager).status_code == 403

    refused = test_client.post(url, headers=world.owner_headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "sso_session_required"
    assert audits(sqlite_session, world.company.id, scim_tokens.ISSUE_REFUSED_ACTION)


def test_deleting_the_connection_ends_scim(sqlite_session, test_client):
    world = World(sqlite_session)
    deleted = test_client.delete(
        f"/v1/companies/{world.company.id}/sso", headers=world.owner_headers
    )
    assert deleted.status_code == 204, deleted.text
    assert sqlite_session.exec(select(ScimToken)).all() == []
    assert (
        test_client.get(f"{world.base}/Users", headers=world.headers).status_code == 401
    )
