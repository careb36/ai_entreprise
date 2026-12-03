"""An Owner configures a connection's directory group sync (issue #716;
``docs/design/sso-group-sync.md``, Y1, Y7, Y8, Y12): only a signed-in human
Owner reaches it, never an API token; the secret is stored encrypted, never
returned, never audited, and refused without a Fernet key; only Entra and
Google connections, and Entra only with the groups claim; a Google key file
gives the account, the key and its id and nothing else; Google mappings are
accepted once the sync is enabled, as lower-cased group addresses; removing
the connection removes the credential. Platform context.
"""

from __future__ import annotations

import json
import secrets
import uuid

import crypto
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from models import SsoDirectorySync
from services.platform import api_tokens
from sqlmodel import select
from sso_directory_world import (
    GOOGLE_GROUP,
    SERVICE_ACCOUNT,
    install,
    key_file,
    new_key,
    pem,
)
from sso_fake_idp import company, connect, member
from sso_group_world import audits, groups_on, mappings_url, team


@pytest.fixture
def fake(monkeypatch):
    return install(monkeypatch)


def _url(company_id: int, suffix: str = "") -> str:
    return f"/v1/companies/{company_id}/sso/directory-sync{suffix}"


def _entra(session, **overrides):
    acme = company(session)
    conn = groups_on(
        session,
        connect(
            session, acme.id, preset="entra", tenant=str(uuid.uuid4()), **overrides
        ),
    )
    owner, headers = member(session, acme.id, "Owner")
    return acme, conn, owner, headers


def _stored(session, conn) -> SsoDirectorySync:
    session.expire_all()
    return session.exec(
        select(SsoDirectorySync).where(SsoDirectorySync.connection_id == conn.id)
    ).one()


def test_only_a_signed_in_human_owner_reaches_the_sync(
    sqlite_session, test_client, fake_idp, fake
):
    acme, _, _, _ = _entra(sqlite_session)
    other = company(sqlite_session)
    _, manager = member(sqlite_session, acme.id, "Manager")
    _, viewer = member(sqlite_session, acme.id, "Viewer")
    _, outsider = member(sqlite_session, other.id, "Owner")
    body = {
        "enabled": True,
        "client_id": str(uuid.uuid4()),
        "secret": secrets.token_urlsafe(16),
    }
    calls = [
        ("get", _url(acme.id), None),
        ("put", _url(acme.id), body),
        ("delete", _url(acme.id), None),
        ("post", _url(acme.id, "/release-guard"), None),
    ]
    for method, url, payload in calls:
        for headers in (manager, viewer, outsider):
            kwargs = {"headers": headers}
            if payload is not None:
                kwargs["json"] = payload
            assert getattr(test_client, method)(url, **kwargs).status_code == 403
        assert getattr(test_client, method)(url).status_code == 401
    _, raw = api_tokens.create_token(sqlite_session, acme.id, "ci", role="Manager")
    token = sqlite_session.exec(select(api_tokens.ApiToken)).all()[-1]
    token.role = "Owner"  # even a token carrying the Owner role is refused
    sqlite_session.add(token)
    sqlite_session.commit()
    bearer = {"Authorization": f"Bearer {raw}"}
    assert test_client.put(_url(acme.id), json=body, headers=bearer).status_code == 403
    assert sqlite_session.exec(select(SsoDirectorySync)).all() == []


def test_an_entra_credential_is_stored_encrypted_and_never_shown(
    sqlite_session, test_client, fake_idp, fake
):
    acme, conn, owner, headers = _entra(sqlite_session)
    secret, client_id = secrets.token_urlsafe(32), str(uuid.uuid4())
    saved = test_client.put(
        _url(acme.id),
        json={"enabled": True, "client_id": client_id.upper(), "secret": secret},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    assert saved.headers["cache-control"] == "no-store"
    body = saved.json()
    assert secret not in saved.text
    assert body["config"]["has_secret"] and body["config"]["client_id"] == client_id
    assert body["status"] == {"state": "never_run", "reason": None}
    assert body["setup"]["permissions"] == [
        "User.ReadBasic.All",
        "GroupMember.Read.All",
    ]
    stored = _stored(sqlite_session, conn)
    assert (
        stored.secret.startswith(crypto.FERNET_PREFIX) and secret not in stored.secret
    )
    assert crypto.decrypt_value(stored.secret) == secret
    (row,) = audits(sqlite_session, acme.id, "sso_directory_sync_created")
    assert row.agent_id == f"human:{owner.email}"
    assert "secret" in row.result["changed"] and secret not in json.dumps(row.result)
    # An omitted secret keeps the stored one.
    again = test_client.put(
        _url(acme.id), json={"enabled": False, "client_id": client_id}, headers=headers
    )
    assert again.status_code == 200 and again.json()["changed"] == ["enabled"]
    assert crypto.decrypt_value(_stored(sqlite_session, conn).secret) == secret
    got = test_client.get(_url(acme.id), headers=headers)
    assert got.status_code == 200 and secret not in got.text


def test_providers_claims_and_shapes_are_checked(
    sqlite_session, test_client, fake_idp, fake
):
    acme, conn, _, headers = _entra(sqlite_session)
    good = {"enabled": True, "client_id": str(uuid.uuid4()), "secret": "s" * 20}
    bad_client = test_client.put(
        _url(acme.id), json={**good, "client_id": "app"}, headers=headers
    )
    assert bad_client.status_code == 422
    no_secret = test_client.put(
        _url(acme.id), json={**good, "secret": None}, headers=headers
    )
    assert no_secret.status_code == 422
    conn.groups_claim = "roles"
    sqlite_session.add(conn)
    sqlite_session.commit()
    roles = test_client.put(_url(acme.id), json=good, headers=headers)
    assert roles.status_code == 422 and "claim_not_groups" in roles.text
    generic = company(sqlite_session)
    connect(sqlite_session, generic.id, slug=f"g-{secrets.token_hex(3)}")
    _, generic_owner = member(sqlite_session, generic.id, "Owner")
    refused = test_client.put(_url(generic.id), json=good, headers=generic_owner)
    assert refused.status_code == 422 and "directory_unavailable" in refused.text
    assert (
        test_client.get(_url(company(sqlite_session).id), headers=headers).status_code
        == 403
    )


def test_without_a_fernet_key_no_credential_is_stored(
    sqlite_session, test_client, fake_idp, fake, monkeypatch
):
    acme, _, _, headers = _entra(sqlite_session)
    monkeypatch.setattr(crypto, "_configured_key", lambda: None)
    body = {
        "enabled": True,
        "client_id": str(uuid.uuid4()),
        "secret": secrets.token_urlsafe(16),
    }
    refused = test_client.put(_url(acme.id), json=body, headers=headers)
    assert refused.status_code == 409 and "encryption_required" in refused.text
    assert sqlite_session.exec(select(SsoDirectorySync)).all() == []


def test_a_google_key_file_gives_the_account_key_and_id_and_nothing_else(
    sqlite_session, test_client, fake_idp, fake
):
    acme = company(sqlite_session)
    conn = connect(sqlite_session, acme.id, preset="google")
    _, headers = member(sqlite_session, acme.id, "Owner")
    key = new_key()
    file = key_file(key, token_uri="https://attacker.test/token")
    saved = test_client.put(
        _url(acme.id),
        json={"enabled": True, "secret": file, "subject": "Admin@Acme.test"},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    config = saved.json()["config"]
    assert (
        config["client_id"] == SERVICE_ACCOUNT
        and config["subject"] == "admin@acme.test"
    )
    assert config["key_id"] == json.loads(file)["private_key_id"]
    stored = crypto.decrypt_value(_stored(sqlite_session, conn).secret)
    assert stored == pem(key) and "attacker.test" not in stored
    assert "PRIVATE KEY" not in saved.text


@pytest.mark.parametrize(
    "secret_of",
    [
        lambda: "not a key",
        lambda: json.dumps({"type": "authorized_user"}),
        lambda: pem(rsa.generate_private_key(public_exponent=65537, key_size=1024)),
        lambda: key_file(new_key(), address="someone@acme.test"),
    ],
)
def test_a_google_secret_that_is_not_a_service_account_key_is_refused(
    sqlite_session, test_client, fake_idp, fake, secret_of
):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, preset="google")
    _, headers = member(sqlite_session, acme.id, "Owner")
    body = {"enabled": True, "client_id": SERVICE_ACCOUNT, "secret": secret_of()}
    assert test_client.put(_url(acme.id), json=body, headers=headers).status_code == 422


def test_google_mappings_need_the_sync_and_are_group_addresses(
    sqlite_session, test_client, fake_idp, fake
):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, preset="google")
    _, headers = member(sqlite_session, acme.id, "Owner")
    platform = team(sqlite_session, acme.id)

    def put_mapping(value):
        return test_client.put(
            mappings_url(acme.id),
            json={
                "groups_enabled": True,
                "groups_claim": "groups",
                "group_role_cap": "Viewer",
                "mappings": [{"group_value": value, "team_id": platform.id}],
            },
            headers=headers,
        )

    refused = put_mapping(GOOGLE_GROUP)
    assert refused.status_code == 422 and "groups_unavailable" in refused.text
    stored = test_client.put(
        _url(acme.id),
        json={"enabled": True, "secret": key_file(new_key())},
        headers=headers,
    )
    assert stored.status_code == 200, stored.text
    assert put_mapping("not an address").status_code == 422
    saved = put_mapping(GOOGLE_GROUP.upper())
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert [m["group_value"] for m in body["mappings"]] == [GOOGLE_GROUP]
    assert body["groups_available"] is True
    assert (
        body["directory_sync"]["enabled"]
        and body["directory_sync"]["state"] == "never_run"
    )


def test_removing_the_sync_or_the_connection_removes_the_credential(
    sqlite_session, test_client, fake_idp, fake
):
    acme, conn, _, headers = _entra(sqlite_session)
    body = {
        "enabled": True,
        "client_id": str(uuid.uuid4()),
        "secret": secrets.token_urlsafe(16),
    }
    assert test_client.put(_url(acme.id), json=body, headers=headers).status_code == 200
    assert test_client.delete(_url(acme.id), headers=headers).status_code == 204
    assert test_client.delete(_url(acme.id), headers=headers).status_code == 404
    assert len(audits(sqlite_session, acme.id, "sso_directory_sync_deleted")) == 1
    assert test_client.put(_url(acme.id), json=body, headers=headers).status_code == 200
    assert (
        test_client.delete(f"/v1/companies/{acme.id}/sso", headers=headers).status_code
        == 204
    )
    sqlite_session.expire_all()
    assert sqlite_session.exec(select(SsoDirectorySync)).all() == []
    assert conn.id is not None


def test_the_guard_is_released_only_when_a_run_held(
    sqlite_session, test_client, fake_idp, fake
):
    acme, _, _, headers = _entra(sqlite_session)
    assert (
        test_client.post(_url(acme.id, "/release-guard"), headers=headers).status_code
        == 404
    )
    body = {
        "enabled": True,
        "client_id": str(uuid.uuid4()),
        "secret": secrets.token_urlsafe(16),
    }
    test_client.put(_url(acme.id), json=body, headers=headers)
    refused = test_client.post(_url(acme.id, "/release-guard"), headers=headers)
    assert refused.status_code == 409 and "not_held" in refused.text
