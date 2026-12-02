"""SCIM integrity under races and across the platform (issue #717, review
of PR #801).

- One live token per connection: the issue and the revocation are
  serialized per connection, and a partial unique index refuses a second
  live row; revocation revokes every live one.
- Every Owner removal (SCIM, an Owner's removal, an access review) takes the
  company's Owner lock before counting.
- A SCIM deactivation, and a DELETE's tombstone, keep the person's SSO
  sign-in from rejoining through auto-join; an Owner's own membership change
  supersedes it, so a provider cannot reverse an Owner's removal.
- The ETag follows what the resource shows; a write that lost a race is a
  412; a listing materializes only its page.
Tokens are minted at run time."""

from __future__ import annotations

import pytest
from models import CompanyInvitation, ScimToken, ScimUser, SsoIdentity
from scim_world import World, audits, configure, find, is_member, patch_active
from services.platform import access_review, locks, scim_tokens, scim_users
from services.platform import scim_directory as directory
from services.platform.scim_protocol import Changes, ScimError
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sso_fake_idp import ISSUER, member, sign_in


@pytest.fixture(autouse=True)
def _scim_env(monkeypatch):
    configure(monkeypatch)


@pytest.fixture
def lock_calls(monkeypatch):
    calls: list[tuple[str, object]] = []
    real = locks.in_transaction

    def record(session, name, ident=0):
        calls.append((name, ident))
        return real(session, name, ident)

    monkeypatch.setattr(locks, "in_transaction", record)
    return calls


def test_a_second_live_token_is_refused_by_the_database(sqlite_session):
    world = World(sqlite_session)
    sqlite_session.add(
        ScimToken(
            company_id=world.company.id,
            connection_id=world.conn.id,
            token_hash=scim_tokens._hash(scim_tokens.PREFIX + "other"),
        )
    )
    with pytest.raises(IntegrityError):
        sqlite_session.commit()
    sqlite_session.rollback()


def test_issue_and_revoke_are_serialized_and_revoke_ends_every_live_token(
    sqlite_session, lock_calls
):
    world = World(sqlite_session)
    scim_tokens.issue(sqlite_session, world.conn, world.owner.email, world.owner.id)
    assert (locks.SCIM_TOKEN, world.conn.id) in lock_calls
    live = sqlite_session.exec(
        select(ScimToken).where(ScimToken.revoked_at.is_(None))
    ).all()
    assert len(live) == 1

    lock_calls.clear()
    assert scim_tokens.revoke(sqlite_session, world.conn, world.owner.email)
    assert lock_calls == [(locks.SCIM_TOKEN, world.conn.id)]
    assert scim_tokens.live(sqlite_session, world.conn.id) is None


def test_every_owner_removal_takes_the_companys_owner_lock(
    sqlite_session, test_client, lock_calls
):
    world = World(sqlite_session)
    key = (locks.COMPANY_OWNERS, world.company.id)
    by_scim, _ = member(sqlite_session, world.company.id, "Owner")
    assert (
        patch_active(
            test_client, world, find(test_client, world, by_scim.email)["id"], False
        ).status_code
        == 200
    )
    assert key in lock_calls

    lock_calls.clear()
    by_owner, _ = member(sqlite_session, world.company.id, "Viewer")
    removed = test_client.delete(
        f"/v1/company/{world.company.id}/members/{by_owner.id}",
        headers=world.owner_headers,
    )
    assert removed.status_code == 204
    assert key in lock_calls

    lock_calls.clear()
    by_review, _ = member(sqlite_session, world.company.id, "Viewer")
    access_review._remove_member(sqlite_session, world.company.id, by_review.id)
    assert key in lock_calls


def _linked(sqlite_session, world, email: str):
    user, _ = member(sqlite_session, world.company.id, "Viewer", email=email)
    sqlite_session.add(
        SsoIdentity(
            user_id=user.id,
            connection_id=world.conn.id,
            issuer=ISSUER,
            subject="subject-1",
        )
    )
    sqlite_session.commit()
    return user


@pytest.mark.parametrize("how", ["deactivate", "delete"])
def test_sign_in_does_not_undo_a_scim_deactivation(
    sqlite_session, test_client, fake_idp, how
):
    world = World(sqlite_session)  # auto-join on
    ana = _linked(sqlite_session, world, "ana@acme.test")
    scim_id = find(test_client, world, ana.email)["id"]
    if how == "delete":
        url = f"{world.base}/Users/{scim_id}"
        assert test_client.delete(url, headers=world.headers).status_code == 204
        # The tombstone: still a 404, and invisible to a filter.
        assert test_client.get(url, headers=world.headers).status_code == 404
        listed = test_client.get(
            f"{world.base}/Users",
            params={"filter": f'userName eq "{ana.email}"'},
            headers=world.headers,
        ).json()
        assert listed["totalResults"] == 0
    else:
        assert patch_active(test_client, world, scim_id, False).status_code == 200

    answer = sign_in(test_client, fake_idp, world.conn.slug)

    assert answer.get("error") == "not_a_member", answer
    assert not is_member(sqlite_session, world.company.id, ana.id)


def test_an_owner_invitation_supersedes_the_mark_and_sign_in_works_again(
    sqlite_session, test_client, fake_idp
):
    from services.platform import invitations

    world = World(sqlite_session)
    ana = _linked(sqlite_session, world, "ana@acme.test")
    scim_id = find(test_client, world, ana.email)["id"]
    patch_active(test_client, world, scim_id, False)
    invitations.join(
        sqlite_session,
        CompanyInvitation(company_id=world.company.id, human_role="Viewer"),
        ana,
    )
    sqlite_session.commit()
    row = sqlite_session.exec(select(ScimUser).where(ScimUser.user_id == ana.id)).one()
    assert row.deactivated_at is None

    answer = sign_in(test_client, fake_idp, world.conn.slug)
    assert "code" in answer, answer


def test_scim_cannot_reverse_an_owner_removal_after_a_reinvitation(
    sqlite_session, test_client
):
    from services.platform import invitations

    world = World(sqlite_session)
    bob, _ = member(sqlite_session, world.company.id, "Viewer")
    scim_id = find(test_client, world, bob.email)["id"]
    assert patch_active(test_client, world, scim_id, False).status_code == 200
    invitations.join(
        sqlite_session,
        CompanyInvitation(company_id=world.company.id, human_role="Viewer"),
        bob,
    )
    sqlite_session.commit()
    removed = test_client.delete(
        f"/v1/company/{world.company.id}/members/{bob.id}",
        headers=world.owner_headers,
    )
    assert removed.status_code == 204

    again = patch_active(test_client, world, scim_id, True)

    assert again.status_code == 409, again.text
    assert not is_member(sqlite_session, world.company.id, bob.id)


def test_an_owner_removal_moves_the_etag(sqlite_session, test_client):
    world = World(sqlite_session)
    eve, _ = member(sqlite_session, world.company.id, "Viewer")
    found = find(test_client, world, eve.email)
    before = found["meta"]["version"]
    test_client.delete(
        f"/v1/company/{world.company.id}/members/{eve.id}",
        headers=world.owner_headers,
    )
    after = test_client.get(f"{world.base}/Users/{found['id']}", headers=world.headers)
    assert after.headers["etag"] != before
    stale = patch_active(test_client, world, found["id"], True, **{"If-Match": before})
    assert stale.status_code == 412


def test_a_write_that_lost_a_race_is_a_412(sqlite_session):
    world = World(sqlite_session)
    fay, _ = member(sqlite_session, world.company.id, "Viewer")
    _, [(row, user)] = directory.page(
        sqlite_session, world.conn, ("userName", fay.email), 1, 10
    )
    expected = scim_users.locked(sqlite_session, world.conn, row, user, None)
    # Another request writes first, from the same snapshot.
    scim_users.apply(
        sqlite_session,
        world.conn,
        world.token,
        row,
        user,
        Changes(external_id="first"),
        {},
        expected,
    )
    with pytest.raises(ScimError) as caught:
        scim_users.apply(
            sqlite_session,
            world.conn,
            world.token,
            row,
            user,
            Changes(external_id="second"),
            {},
            expected,
        )
    assert caught.value.status == 412
    sqlite_session.refresh(row)
    assert row.external_id == "first"
    assert len(audits(sqlite_session, world.company.id, "scim_user_updated")) == 1


def test_a_listing_materializes_only_its_page(sqlite_session, test_client):
    world = World(sqlite_session)
    for _ in range(4):
        member(sqlite_session, world.company.id, "Viewer")

    counted = test_client.get(
        f"{world.base}/Users", params={"count": 0}, headers=world.headers
    ).json()
    assert counted["totalResults"] == 5 and counted["Resources"] == []
    assert sqlite_session.exec(select(ScimUser)).all() == []

    one = test_client.get(
        f"{world.base}/Users",
        params={"startIndex": 3, "count": 2},
        headers=world.headers,
    ).json()
    assert one["totalResults"] == 5 and len(one["Resources"]) == 2
    assert len(sqlite_session.exec(select(ScimUser)).all()) == 2
