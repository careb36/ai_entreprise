"""What a SCIM Group push does to teams (issue #717; ``docs/design/scim.md``,
Groups): the group mapping's rules of #703 and #716, applied to the
provider's groups.

The threats proved here: G-E1 (a group mapped above the cap adds nobody),
G-E2 (an Owner-managed team or another company's is never written), G-E3 (a
rename is evaluated as an add), G-E4 for a person who is not a member, G-T1
(manual exceptions and exclusions hold), G-T2 (a group never pushed, or
deleted, removes nobody), G-D1 (an unmapped group costs no evaluation) and
G-R1 (each change is recorded with the token and the request).
"""

from __future__ import annotations

import pytest
from models import SsoManualException, SsoTeamExclusion
from scim_world import (
    World,
    configure,
    patch_active,
    patch_group,
    push_group,
    scim_id_of,
)
from sso_fake_idp import company, member
from sso_group_world import (
    audits,
    groups_on,
    members_of,
    observations,
    pair,
    periods,
    team,
)


@pytest.fixture(autouse=True)
def _scim_env(monkeypatch):
    configure(monkeypatch)


def _world(session, cap: str = "Viewer", **connection) -> World:
    world = World(session, **connection)
    groups_on(session, world.conn, cap=cap)
    return world


def _person(client, world: World):
    user, _ = member(world.session, world.company.id, "Viewer")
    return user, scim_id_of(client, world, user.email)


def test_a_push_adds_and_removes_with_the_token_as_actor(sqlite_session, test_client):
    """G-R1: the observation, the periods and both audit rows."""
    world = _world(sqlite_session)
    eng = team(sqlite_session, world.company.id)
    pair(sqlite_session, world.conn, "Engineering", eng)
    ana, ana_id = _person(test_client, world)

    group = push_group(test_client, world, "Engineering", [ana_id]).json()

    assert members_of(sqlite_session, eng.id) == [ana.id]
    actor = f"scim-token:{world.token.id}"
    (opened,) = periods(sqlite_session, eng.id, ana.id)
    (seen,) = observations(sqlite_session, world.conn.id)
    assert opened.started_by == actor and opened.started_observation_id == seen.id
    assert (seen.source, seen.state, seen.matched_values) == (
        "scim",
        "present",
        ["Engineering"],
    )
    (sync,) = audits(sqlite_session, world.company.id, "sso_group_sync")
    assert sync.agent_id == actor and sync.details["source"] == "scim"
    assert sync.details["scim_group_id"] == group["id"]
    assert len(sync.details["request"]["sha256"]) == 64
    (created,) = audits(sqlite_session, world.company.id, "scim_group_created")
    assert created.result["memberships_added"] == 1

    removed = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "remove", "path": f'members[value eq "{ana_id}"]'},
    )

    assert removed.status_code == 200, removed.text
    assert members_of(sqlite_session, eng.id) == []
    (closed,) = periods(sqlite_session, eng.id, ana.id)
    assert closed.ended_by == actor
    assert observations(sqlite_session, world.conn.id)[-1].state == "empty"


def test_a_group_mapped_above_the_cap_adds_nobody(sqlite_session, test_client):
    """G-E1."""
    world = _world(sqlite_session, cap="Viewer")
    leads = team(sqlite_session, world.company.id, role="Manager")
    pair(sqlite_session, world.conn, "Leads", leads)
    _, ana_id = _person(test_client, world)

    push_group(test_client, world, "Leads", [ana_id])

    assert members_of(sqlite_session, leads.id) == []
    (row,) = audits(sqlite_session, world.company.id, "sso_group_sync")
    assert {"team_id": leads.id, "reason": "role_above_cap"} in row.result["skipped"]


def test_owner_managed_and_other_companies_teams_are_never_written(
    sqlite_session, test_client
):
    """G-E2."""
    world = _world(sqlite_session)
    by_hand = team(sqlite_session, world.company.id, source="owner")
    elsewhere = team(sqlite_session, company(sqlite_session).id)
    pair(sqlite_session, world.conn, "Admins", by_hand)
    pair(sqlite_session, world.conn, "Admins", elsewhere)
    _, ana_id = _person(test_client, world)

    push_group(test_client, world, "Admins", [ana_id])

    assert members_of(sqlite_session, by_hand.id) == []
    assert members_of(sqlite_session, elsewhere.id) == []
    (seen,) = observations(sqlite_session, world.conn.id)
    assert {s["reason"] for s in seen.skipped} == {"not_sso_managed", "other_company"}


def test_a_rename_is_evaluated_as_an_add(sqlite_session, test_client):
    """G-E3: renamed onto a team above the cap, nobody is added; onto a team
    within it, the members are."""
    world = _world(sqlite_session, cap="Viewer")
    leads = team(sqlite_session, world.company.id, role="Manager")
    readers = team(sqlite_session, world.company.id, role="Viewer")
    pair(sqlite_session, world.conn, "Leads", leads)
    pair(sqlite_session, world.conn, "Readers", readers)
    ana, ana_id = _person(test_client, world)
    group = push_group(test_client, world, "Unmapped", [ana_id]).json()

    to_leads = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "replace", "path": "displayName", "value": "Leads"},
    )
    to_readers = patch_group(
        test_client,
        world,
        group["id"],
        {"op": "replace", "path": "displayName", "value": "Readers"},
    )

    assert to_leads.status_code == 200 and to_readers.status_code == 200
    assert members_of(sqlite_session, leads.id) == []
    assert members_of(sqlite_session, readers.id) == [ana.id]


def test_manual_exceptions_and_exclusions_hold(sqlite_session, test_client):
    """G-T1."""
    world = _world(sqlite_session)
    kept = team(sqlite_session, world.company.id)
    barred = team(sqlite_session, world.company.id)
    pair(sqlite_session, world.conn, "Kept", kept)
    pair(sqlite_session, world.conn, "Barred", barred)
    ana, ana_id = _person(test_client, world)
    kept_group = push_group(test_client, world, "Kept", [ana_id]).json()
    assert members_of(sqlite_session, kept.id) == [ana.id]
    sqlite_session.add(
        SsoManualException(
            company_id=world.company.id,
            team_id=kept.id,
            user_id=ana.id,
            created_by=world.owner.id,
        )
    )
    sqlite_session.add(
        SsoTeamExclusion(
            company_id=world.company.id,
            team_id=barred.id,
            user_id=ana.id,
            created_by=world.owner.id,
            reason="segregation of duties",
        )
    )
    sqlite_session.commit()

    patch_group(
        test_client, world, kept_group["id"], {"op": "remove", "path": "members"}
    )
    push_group(test_client, world, "Barred", [ana_id])

    assert members_of(sqlite_session, kept.id) == [ana.id]
    assert members_of(sqlite_session, barred.id) == []
    reasons = {
        s["reason"]
        for o in observations(sqlite_session, world.conn.id)
        for s in o.skipped
    }
    assert {"manual_exception", "excluded"} <= reasons


def test_a_group_never_pushed_or_deleted_removes_nobody(sqlite_session, test_client):
    """G-T2: a team mapped from two groups, only one pushed; and a DELETE."""
    world = _world(sqlite_session)
    both = team(sqlite_session, world.company.id)
    pair(sqlite_session, world.conn, "Pushed", both)
    pair(sqlite_session, world.conn, "NeverPushed", both)
    ana, ana_id = _person(test_client, world)
    group = push_group(test_client, world, "Pushed", [ana_id]).json()
    assert members_of(sqlite_session, both.id) == [ana.id]

    patch_group(test_client, world, group["id"], {"op": "remove", "path": "members"})

    assert members_of(sqlite_session, both.id) == [ana.id]
    last = observations(sqlite_session, world.conn.id)[-1]
    assert {"team_id": both.id, "reason": "group_not_pushed"} in last.skipped

    solo = team(sqlite_session, world.company.id)
    pair(sqlite_session, world.conn, "Solo", solo)
    solo_group = push_group(test_client, world, "Solo", [ana_id]).json()
    assert members_of(sqlite_session, solo.id) == [ana.id]

    gone = test_client.delete(
        f"{world.base}/Groups/{solo_group['id']}", headers=world.headers
    )

    assert gone.status_code == 204
    assert members_of(sqlite_session, solo.id) == [ana.id]


def test_an_unmapped_group_or_the_mapping_off_writes_no_team(
    sqlite_session, test_client
):
    """G-D1 (no evaluation for an unmapped group) and R22 (mapping off)."""
    world = _world(sqlite_session)
    eng = team(sqlite_session, world.company.id)
    pair(sqlite_session, world.conn, "Engineering", eng)
    _, ana_id = _person(test_client, world)

    push_group(test_client, world, "Payroll", [ana_id])
    assert observations(sqlite_session, world.conn.id) == []

    world.conn.groups_enabled = False
    sqlite_session.add(world.conn)
    sqlite_session.commit()
    push_group(test_client, world, "Engineering", [ana_id])

    assert members_of(sqlite_session, eng.id) == []
    assert observations(sqlite_session, world.conn.id) == []


def test_a_deactivated_person_gets_no_team_until_reactivated(
    sqlite_session, test_client
):
    """G-E4: a group never makes anyone a member; SCIM's reactivation gives
    back the teams of the groups the provider still says."""
    world = _world(sqlite_session)
    eng = team(sqlite_session, world.company.id)
    pair(sqlite_session, world.conn, "Engineering", eng)
    ana, ana_id = _person(test_client, world)
    assert patch_active(test_client, world, ana_id, False).status_code == 200

    push_group(test_client, world, "Engineering", [ana_id])

    assert members_of(sqlite_session, eng.id) == []
    assert observations(sqlite_session, world.conn.id) == []

    back = patch_active(test_client, world, ana_id, True)

    assert back.status_code == 200, back.text
    assert members_of(sqlite_session, eng.id) == [ana.id]


def test_entra_groups_match_by_their_object_id(sqlite_session, test_client):
    world = _world(sqlite_session, preset="entra")
    eng = team(sqlite_session, world.company.id)
    object_id = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"
    pair(sqlite_session, world.conn, object_id, eng)
    ana, ana_id = _person(test_client, world)

    push_group(
        test_client, world, "Engineering", [ana_id], externalId=object_id.upper()
    )

    assert members_of(sqlite_session, eng.id) == [ana.id]
