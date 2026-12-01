"""The directory group sync applies the mapping as a sign-in does, off the
sign-in path (issue #716; ``docs/design/sso-group-sync.md``, Y2, Y3, Y6,
Y10, Y11): a run adds and removes through the same rules, periods and
``sso_group_sync`` audit row, with ``sso-directory-sync:<id>`` as the actor;
only the matched values, the count and the backend's sha256 are stored; an
unchanged reading is not written again; Google is read page by page by the
person's id with a signed assertion; other companies are never touched; an
old read never overwrites a newer state; the sign-in records the directory
id from its validated token and calls no directory. Platform context.
"""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from models import (
    SsoDirectorySyncRun,
    SsoGroupObservation,
    SsoIdentity,
    SsoManualException,
    SsoTeamExclusion,
    TeamMember,
)
from prometheus_client import REGISTRY
from services.platform import (
    sso_directory_reader,
    sso_directory_sync,
    sso_group_config,
    teams,
)
from sqlmodel import select
from sso_directory_world import (
    ENTRA_GROUP,
    GOOGLE_GROUP,
    OTHER_ENTRA_GROUP,
    SERVICE_ACCOUNT,
    UNMAPPED_ENTRA_GROUP,
    UNMAPPED_GOOGLE_GROUP,
    entra_world,
    google_world,
    guid,
    install,
    person,
    run,
    sync_row,
)
from sso_fake_idp import ISSUER, company, connect, sign_in
from sso_group_world import (
    audits,
    groups_on,
    members_of,
    now,
    observations,
    pair,
    periods,
    team,
)


@pytest.fixture
def fake(monkeypatch):
    return install(monkeypatch)


def _metric(name, **labels) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_a_run_adds_and_removes_with_the_sync_as_actor(sqlite_session, fake):
    acme, conn, platform, _ = entra_world(sqlite_session)
    ana_oid, bob_oid = guid(), guid()
    ana = person(sqlite_session, conn, ana_oid)
    bob = person(sqlite_session, conn, bob_oid)
    sqlite_session.add(
        TeamMember(company_id=acme.id, team_id=platform.id, user_id=bob.id)
    )
    teams.open_membership(sqlite_session, platform, bob.id, by="owner:1")
    sqlite_session.commit()
    fake.groups = {ana_oid: [ENTRA_GROUP.upper(), UNMAPPED_ENTRA_GROUP], bob_oid: []}
    added = _metric("fabrique_sso_group_sync_memberships_total", action="added")
    ok = _metric(
        "fabrique_sso_group_sync_runs_total",
        provider="entra",
        outcome="ok",
        reason="applied",
    )

    result = run(sqlite_session, conn)

    assert (result.outcome, result.reason) == ("ok", "applied")
    assert members_of(sqlite_session, platform.id) == [ana.id]
    actor = f"sso-directory-sync:{conn.id}"
    (opened,) = periods(sqlite_session, platform.id, ana.id)
    assert opened.started_by == actor
    first, second = observations(sqlite_session, conn.id)
    assert opened.started_observation_id == first.id
    assert (first.source, first.state, first.applied) == (
        "directory_sync",
        "present",
        True,
    )
    assert first.matched_values == [ENTRA_GROUP] and first.value_count == 2
    assert first.values_sha256 and first.token_iat is None
    assert (second.state, second.value_count, second.matched_values) == ("empty", 0, [])
    (closed,) = periods(sqlite_session, platform.id, bob.id)
    assert closed.ended_by == actor and closed.ended_observation_id == second.id
    rows = audits(sqlite_session, acme.id, "sso_group_sync")
    assert {r.agent_id for r in rows} == {actor}
    assert {r.details["source"] for r in rows} == {"directory_sync"}
    assert all(r.decision_signature and r.chain_hash for r in rows)
    # Data minimisation (decision 4): the unmapped group is stored nowhere.
    stored = json.dumps(
        [[r.details, r.result] for r in rows]
        + [o.matched_values for o in observations(sqlite_session, conn.id)]
    )
    assert (
        UNMAPPED_ENTRA_GROUP not in stored
        and UNMAPPED_ENTRA_GROUP.upper() not in stored
    )
    assert (result.people_read, result.people_applied) == (2, 2)
    assert (result.memberships_added, result.memberships_removed) == (1, 1)
    assert result.requests == 3  # the token and two reads
    assert (
        _metric("fabrique_sso_group_sync_memberships_total", action="added")
        == added + 1
    )
    assert (
        _metric(
            "fabrique_sso_group_sync_runs_total",
            provider="entra",
            outcome="ok",
            reason="applied",
        )
        == ok + 1
    )
    state = sync_row(sqlite_session, conn)
    assert state.last_outcome == "ok" and state.last_ok_at and state.failures == 0


def test_an_unchanged_reading_is_not_written_again(sqlite_session, fake):
    _, conn, platform, _ = entra_world(sqlite_session)
    oid = guid()
    ana = person(sqlite_session, conn, oid)
    fake.groups = {oid: [ENTRA_GROUP]}
    run(sqlite_session, conn)
    second = run(sqlite_session, conn)
    assert len(observations(sqlite_session, conn.id)) == 1
    assert (second.people_read, second.people_unchanged, second.people_applied) == (
        1,
        1,
        0,
    )
    assert members_of(sqlite_session, platform.id) == [ana.id]
    # A changed list (same matches) is written again, as a new observation.
    fake.groups = {oid: [ENTRA_GROUP, OTHER_ENTRA_GROUP]}
    run(sqlite_session, conn)
    assert len(observations(sqlite_session, conn.id)) == 2


def test_google_is_read_by_the_persons_id_page_by_page_with_a_signed_assertion(
    sqlite_session, fake
):
    _, conn, platform, _ = google_world(sqlite_session, fake, subject="admin@acme.test")
    ana = person(sqlite_session, conn, "1234567890")
    fake.page_size = 2
    fake.groups = {
        "1234567890": ["a@acme.test", UNMAPPED_GOOGLE_GROUP, GOOGLE_GROUP.upper()]
    }
    result = run(sqlite_session, conn)
    assert result.outcome == "ok", result.reason
    assert members_of(sqlite_session, platform.id) == [ana.id]
    (claims,) = fake.assertions
    assert claims["iss"] == SERVICE_ACCOUNT and claims["sub"] == "admin@acme.test"
    assert (
        claims["scope"]
        == "https://www.googleapis.com/auth/admin.directory.group.readonly"
    )
    assert claims["exp"] - claims["iat"] <= 3600
    reads = fake.reads()
    assert len(reads) == 2 and {r.url.params["userKey"] for r in reads} == {
        "1234567890"
    }
    (seen,) = observations(sqlite_session, conn.id)
    assert seen.matched_values == [GOOGLE_GROUP] and seen.value_count == 3


def test_another_companys_people_and_teams_are_never_touched(sqlite_session, fake):
    _, conn, platform, _ = entra_world(sqlite_session)
    other = company(sqlite_session)
    foreign = team(sqlite_session, other.id)
    pair(
        sqlite_session, conn, OTHER_ENTRA_GROUP, foreign
    )  # a stale pair to another company
    other_conn = groups_on(
        sqlite_session, connect(sqlite_session, other.id, preset="entra", tenant=guid())
    )
    outsider = person(sqlite_session, other_conn, guid())
    oid = guid()
    ana = person(sqlite_session, conn, oid)
    fake.groups = {oid: [ENTRA_GROUP, OTHER_ENTRA_GROUP]}
    run(sqlite_session, conn)
    assert members_of(sqlite_session, platform.id) == [ana.id]
    assert members_of(sqlite_session, foreign.id) == []
    (seen,) = observations(sqlite_session, conn.id)
    assert {"team_id": foreign.id, "reason": "other_company"} in seen.skipped
    asked = {r.url.path.split("/")[3] for r in fake.reads()}
    assert asked == {oid}
    assert outsider.id not in {o.user_id for o in observations(sqlite_session, conn.id)}


def test_an_old_read_never_overwrites_a_newer_state(sqlite_session, fake):
    acme, conn, platform, _ = entra_world(sqlite_session)
    oid = guid()
    ana = person(sqlite_session, conn, oid)
    # A sign-in applied after this run's read (its clock is ahead of the read).
    sqlite_session.add(
        SsoGroupObservation(
            company_id=acme.id,
            connection_id=conn.id,
            user_id=ana.id,
            source="sign_in",
            observed_at=now() + timedelta(hours=1),
            token_iat=now(),
            claim_name="groups",
            state="empty",
            applied=True,
        )
    )
    sqlite_session.commit()
    fake.groups = {oid: [ENTRA_GROUP]}
    result = run(sqlite_session, conn)
    assert result.outcome == "ok" and result.people_skipped == 1
    assert members_of(sqlite_session, platform.id) == []
    assert len(observations(sqlite_session, conn.id)) == 1


def test_a_person_unknown_to_the_directory_changes_nothing(sqlite_session, fake):
    acme, conn, platform, _ = entra_world(sqlite_session)
    oid = guid()
    ana = person(sqlite_session, conn, oid)
    sqlite_session.add(
        TeamMember(company_id=acme.id, team_id=platform.id, user_id=ana.id)
    )
    sqlite_session.commit()
    fake.groups = {}
    result = run(sqlite_session, conn)
    assert result.outcome == "ok" and result.people_absent == 1
    assert members_of(sqlite_session, platform.id) == [ana.id]
    (seen,) = observations(sqlite_session, conn.id)
    assert (seen.state, seen.applied) == ("absent", False)
    assert {"team_id": None, "reason": "not_in_directory"} in seen.skipped
    run(sqlite_session, conn)
    assert len(observations(sqlite_session, conn.id)) == 1  # not written again


def test_exclusions_and_manual_exceptions_hold_as_at_sign_in(sqlite_session, fake):
    acme, conn, platform, boss = entra_world(sqlite_session)
    kept_team = team(sqlite_session, acme.id)
    pair(sqlite_session, conn, OTHER_ENTRA_GROUP, kept_team)
    oid = guid()
    ana = person(sqlite_session, conn, oid)
    sqlite_session.add(
        TeamMember(company_id=acme.id, team_id=kept_team.id, user_id=ana.id)
    )
    sqlite_session.add(
        SsoTeamExclusion(
            company_id=acme.id,
            team_id=platform.id,
            user_id=ana.id,
            created_by=boss.id,
            reason="break-glass for the test",
        )
    )
    sqlite_session.add(
        SsoManualException(
            company_id=acme.id, team_id=kept_team.id, user_id=ana.id, created_by=boss.id
        )
    )
    sqlite_session.commit()
    fake.groups = {oid: [ENTRA_GROUP]}
    run(sqlite_session, conn)
    assert members_of(sqlite_session, platform.id) == []
    assert members_of(sqlite_session, kept_team.id) == [ana.id]
    (row,) = audits(sqlite_session, acme.id, "sso_group_sync")
    reasons = {c["because"] for c in row.result["changes"] if c["action"] == "skipped"}
    assert reasons == {"excluded", "manual_exception"}
    # The same skips at the next run are a repeat: not recorded again.
    run(sqlite_session, conn)
    assert len(audits(sqlite_session, acme.id, "sso_group_sync")) == 1
    assert len(observations(sqlite_session, conn.id)) == 1


def test_people_without_a_directory_id_are_not_read_and_the_cursor_walks_on(
    sqlite_session, fake, monkeypatch
):
    _, conn, platform, _ = entra_world(sqlite_session)
    person(sqlite_session, conn, None)
    first_oid, second_oid = guid(), guid()
    first = person(sqlite_session, conn, first_oid)
    second = person(sqlite_session, conn, second_oid)
    fake.groups = {first_oid: [ENTRA_GROUP], second_oid: [ENTRA_GROUP]}
    monkeypatch.setattr(sso_directory_sync, "MAX_PEOPLE", 1)
    run(sqlite_session, conn)
    assert members_of(sqlite_session, platform.id) == [first.id]
    assert sync_row(sqlite_session, conn).cursor_user_id == first.id
    run(sqlite_session, conn)
    assert members_of(sqlite_session, platform.id) == sorted([first.id, second.id])
    run(sqlite_session, conn)  # the end of the list: back to the start
    assert sync_row(sqlite_session, conn).cursor_user_id == first.id
    assert len(fake.reads()) == 3


def test_removing_a_pair_removes_who_the_sync_alone_justified(sqlite_session, fake):
    _, conn, platform, boss = entra_world(sqlite_session)
    oid = guid()
    person(sqlite_session, conn, oid)
    fake.groups = {oid: [ENTRA_GROUP]}
    run(sqlite_session, conn)
    assert len(members_of(sqlite_session, platform.id)) == 1
    sso_group_config.save(
        sqlite_session, conn, boss, enabled=True, claim="groups", cap="Viewer", pairs=[]
    )
    assert members_of(sqlite_session, platform.id) == []


def _entra_sign_in_world(session):
    acme = company(session)
    tenant = guid()
    conn = groups_on(session, connect(session, acme.id, preset="entra", tenant=tenant))
    return acme, conn, tenant


def test_the_sign_in_records_the_oid_of_its_own_tenant_and_calls_no_directory(
    sqlite_session, test_client, fake_idp, monkeypatch
):
    calls = []
    monkeypatch.setattr(
        sso_directory_reader,
        "HTTP_TRANSPORT",
        httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(500)),
    )
    _, conn, tenant = _entra_sign_in_world(sqlite_session)
    oid = guid()
    fake_idp.claims = {
        "oid": oid.upper(),
        "tid": tenant,
        "groups": None,
        "hasgroups": True,
    }
    assert "code" in sign_in(test_client, fake_idp, conn.slug)
    sqlite_session.expire_all()
    identity = sqlite_session.exec(
        select(SsoIdentity).where(SsoIdentity.connection_id == conn.id)
    ).one()
    assert identity.directory_id == oid
    # Another tenant's token gives no directory id; nothing was fetched.
    fake_idp.claims = {"oid": guid(), "tid": guid()}
    assert "code" in sign_in(test_client, fake_idp, conn.slug)
    sqlite_session.expire_all()
    assert sqlite_session.get(SsoIdentity, identity.id).directory_id is None
    assert calls == []
    assert {httpx.URL(u).host for u in fake_idp.requests} == {httpx.URL(ISSUER).host}


def test_a_google_sign_in_records_its_numeric_subject(
    sqlite_session, test_client, fake_idp
):
    acme = company(sqlite_session)
    conn = connect(sqlite_session, acme.id, preset="google")
    fake_idp.claims = {"sub": "109876543210"}
    assert "code" in sign_in(test_client, fake_idp, conn.slug)
    sqlite_session.expire_all()
    identity = sqlite_session.exec(
        select(SsoIdentity).where(SsoIdentity.connection_id == conn.id)
    ).one()
    assert identity.directory_id == "109876543210"


def test_every_run_leaves_one_record(sqlite_session, fake):
    _, conn, _, _ = entra_world(sqlite_session)
    run(sqlite_session, conn)
    run(sqlite_session, conn)
    sqlite_session.expire_all()
    rows = sqlite_session.exec(
        select(SsoDirectorySyncRun).where(SsoDirectorySyncRun.connection_id == conn.id)
    ).all()
    assert [(r.outcome, r.people_read) for r in rows] == [("ok", 0), ("ok", 0)]
