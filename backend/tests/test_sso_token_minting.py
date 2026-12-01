"""API tokens under a requirement of SSO (issue #684; ``docs/archive/design/SSO.md``,
decision 1; NIST SP 800-63B §4 and 800-63C).

While a company requires SSO, a token is minted only from a session that
signed in through SSO: a Bearer login (no session family), a password
session (a break-glass Owner) or an owner action is refused with 403
``sso_session_required``, and the refusal is audited. The sign-in method is
the server-side session family's, never the caller's word. Tokens minted
before the requirement keep working; the access review lists each working
token whose minting was not audited from an SSO sign-in as "created without
SSO"."""

from __future__ import annotations

import auth_tokens
from models import AuditLog
from services.platform import access_review, api_tokens, sessions
from sqlmodel import select
from sso_fake_idp import company, connect, member

URL = "/v1/auth/tokens"


def _session_headers(session, user, method: str) -> dict:
    """A Bearer access token naming a live session family started with *method*."""
    issued = sessions.start(session, user.id, method)
    token = auth_tokens.create_access_token(
        user_id=user.id,
        email=user.email,
        session_id=issued.family.public_id,
        csrf_hash=issued.family.csrf_hash,
    )
    return {"Authorization": f"Bearer {token}"}


def _mint(client, company_id: int, headers: dict, name: str = "ci"):
    return client.post(
        URL, json={"company_id": company_id, "name": name}, headers=headers
    )


def _audits(session, company_id: int, action: str) -> list[AuditLog]:
    return list(
        session.exec(
            select(AuditLog).where(
                AuditLog.company_id == company_id, AuditLog.action == action
            )
        ).all()
    )


def test_a_company_requiring_sso_refuses_a_token_from_a_non_sso_sign_in(
    sqlite_session, test_client, fake_idp
):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, require_sso=True)
    user, bearer = member(sqlite_session, acme.id, "Manager")
    password = _session_headers(sqlite_session, user, "password")

    for headers in (bearer, password):
        refused = _mint(test_client, acme.id, headers)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"]["code"] == "sso_session_required"
        assert "single sign-on" in refused.json()["detail"]["message"]
    assert api_tokens.list_tokens(sqlite_session, acme.id) == []
    # Audited, once per person and hour: a retrying script cannot flood it.
    (row,) = _audits(sqlite_session, acme.id, api_tokens.CREATE_REFUSED_ACTION)
    assert row.result["reason"] == "sso_session_required"
    assert row.agent_id == f"human:{user.email}"


def test_an_sso_session_mints_and_the_minting_is_audited_with_its_method(
    sqlite_session, test_client, fake_idp
):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, require_sso=True)
    user, _ = member(sqlite_session, acme.id, "Manager")

    minted = _mint(test_client, acme.id, _session_headers(sqlite_session, user, "sso"))

    assert minted.status_code == 200, minted.text
    (row,) = _audits(sqlite_session, acme.id, api_tokens.CREATED_ACTION)
    assert row.details["token_id"] == minted.json()["id"]
    assert row.result == {"sign_in_method": "sso"}
    assert "token" not in row.details and "token_hash" not in row.details


def test_a_revoked_sso_session_does_not_count(sqlite_session, test_client, fake_idp):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, require_sso=True)
    user, _ = member(sqlite_session, acme.id, "Manager")
    headers = _session_headers(sqlite_session, user, "sso")
    sessions.revoke_users(sqlite_session, [user.id], "logout")

    assert _mint(test_client, acme.id, headers).status_code == 401


def test_without_the_requirement_any_sign_in_mints(
    sqlite_session, test_client, fake_idp
):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, require_sso=False)
    _, bearer = member(sqlite_session, acme.id, "Manager")

    minted = _mint(test_client, acme.id, bearer)

    assert minted.status_code == 200, minted.text
    (row,) = _audits(sqlite_session, acme.id, api_tokens.CREATED_ACTION)
    assert row.result == {"sign_in_method": None}


def test_a_disabled_connection_requires_nothing(sqlite_session):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, require_sso=True, enabled=False)
    assert api_tokens.sso_required(sqlite_session, acme.id) is False
    assert api_tokens.sso_refusal(sqlite_session, acme.id, None) is None


def test_the_refusal_rule(sqlite_session):
    acme = company(sqlite_session)
    connect(sqlite_session, acme.id, require_sso=True)
    assert api_tokens.sso_refusal(sqlite_session, acme.id, "sso") is None
    for method in ("password", None, "anything"):
        assert (
            api_tokens.sso_refusal(sqlite_session, acme.id, method)
            == "sso_session_required"
        )


def test_tokens_from_before_the_requirement_keep_working_and_are_listed(
    sqlite_session, test_client, fake_idp
):
    acme = company(sqlite_session)
    conn = connect(sqlite_session, acme.id, require_sso=False)
    owner, owner_h = member(sqlite_session, acme.id, "Owner")
    before = _mint(test_client, acme.id, owner_h, "before").json()
    legacy, legacy_raw = api_tokens.create_token(
        sqlite_session, acme.id, "no audit", owner.email, created_by_user_id=owner.id
    )
    # A token from before the minting was audited: no row proves SSO.
    for row in _audits(sqlite_session, acme.id, api_tokens.CREATED_ACTION):
        if row.details["token_id"] == legacy.id:
            sqlite_session.delete(row)
    sqlite_session.commit()
    flags = {t["id"]: t["created_without_sso"] for t in _review(sqlite_session, acme)}
    assert flags == {before["id"]: False, legacy.id: False}  # no requirement yet

    conn.require_sso = True
    sqlite_session.add(conn)
    sqlite_session.commit()
    sso = _mint(
        test_client, acme.id, _session_headers(sqlite_session, owner, "sso"), "sso"
    ).json()

    # The token minted before still works ...
    assert api_tokens.verify(sqlite_session, before["token"]) is not None
    assert api_tokens.verify(sqlite_session, legacy_raw) is not None
    # ... and the review lists it, and the unproven one, as created without SSO.
    flags = {t["id"]: t["created_without_sso"] for t in _review(sqlite_session, acme)}
    assert flags == {before["id"]: True, legacy.id: True, sso["id"]: False}
    listed = test_client.get(f"/v1/companies/{acme.id}/access-review", headers=owner_h)
    assert listed.status_code == 200
    by_id = {t["id"]: t for t in listed.json()["tokens"]}
    assert by_id[before["id"]]["created_without_sso"] is True


def _review(session, acme) -> list[dict]:
    return access_review.listing(session, acme.id)["tokens"]
