"""The directory group sync degrades without harm (issue #716;
``docs/design/sso-group-sync.md``, Y1, Y4, Y5, Y6, Y9): a failure during the
read changes nothing, names its reason, is counted in ``/metrics`` and backs
off; a short throttle is waited out, a long one ends the run with the wait
asked; a run that would remove too many at once is held until an Owner
releases it; a connection that cannot be synced is skipped with a named
reason and no request; an overage or a malformed answer changes nothing; a
connection with no successful run for too long is reported stale. Platform
context.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import crypto
import httpx
import pytest
from cryptography.fernet import Fernet
from models import TeamMember
from prometheus_client import REGISTRY
from services.platform import locks, sso_directory, sso_directory_sync, teams
from sso_directory_world import (
    ENTRA_GROUP,
    entra_world,
    guid,
    install,
    person,
    run,
    sync_row,
)
from sso_group_world import audits, members_of, now, observations


@pytest.fixture
def fake(monkeypatch):
    return install(monkeypatch)


def _runs(outcome: str, reason: str, provider: str = "entra") -> float:
    labels = {"provider": provider, "outcome": outcome, "reason": reason}
    return (
        REGISTRY.get_sample_value("fabrique_sso_group_sync_runs_total", labels) or 0.0
    )


def _requests(outcome: str) -> float:
    labels = {"provider": "entra", "outcome": outcome}
    value = REGISTRY.get_sample_value("fabrique_sso_group_sync_requests_total", labels)
    return value or 0.0


def _member(session, acme, team_row, user):
    session.add(TeamMember(company_id=acme.id, team_id=team_row.id, user_id=user.id))
    teams.open_membership(session, team_row, user.id, by="owner:1")
    session.commit()


def test_a_failure_during_the_read_changes_nothing_and_is_counted(sqlite_session, fake):
    acme, conn, platform, _ = entra_world(sqlite_session)
    first_oid, second_oid = guid(), guid()
    first = person(sqlite_session, conn, first_oid)
    person(sqlite_session, conn, second_oid)
    fake.groups = {first_oid: [ENTRA_GROUP], second_oid: [ENTRA_GROUP]}
    fake.script = [
        httpx.Response(200, json={"value": [ENTRA_GROUP]}),
        httpx.Response(500, text="the directory broke"),
    ]
    before = _runs("failed", "bad_answer")
    result = run(sqlite_session, conn)
    assert (result.outcome, result.reason) == ("failed", "bad_answer")
    # The first person's good read is not applied either.
    assert members_of(sqlite_session, platform.id) == []
    assert observations(sqlite_session, conn.id) == []
    assert _runs("failed", "bad_answer") == before + 1
    state = sync_row(sqlite_session, conn)
    assert state.failures == 1 and state.backoff_until > now()
    assert state.last_outcome == "failed" and state.last_reason == "bad_answer"
    (failed,) = audits(sqlite_session, acme.id, "sso_directory_sync_failed")
    assert failed.agent_id == f"sso-directory-sync:{conn.id}"
    assert failed.result["reason"] == "bad_answer"
    # A second failure in a row backs off longer and is not audited again.
    first_wait = state.backoff_until - state.last_run_at
    fake.script = [httpx.Response(500)]
    run(sqlite_session, conn)
    state = sync_row(sqlite_session, conn)
    assert state.failures == 2 and state.backoff_until - state.last_run_at > first_wait
    assert len(audits(sqlite_session, acme.id, "sso_directory_sync_failed")) == 1
    # Recovery is audited once and clears the backoff.
    run(sqlite_session, conn)
    state = sync_row(sqlite_session, conn)
    assert (state.failures, state.backoff_until) == (0, None)
    assert members_of(sqlite_session, platform.id) != [] and first.id in members_of(
        sqlite_session, platform.id
    )
    assert len(audits(sqlite_session, acme.id, "sso_directory_sync_recovered")) == 1


def test_a_long_throttle_ends_the_run_and_backs_off_at_least_as_asked(
    sqlite_session, fake
):
    _, conn, platform, _ = entra_world(sqlite_session)
    oid = guid()
    person(sqlite_session, conn, oid)
    fake.groups = {oid: [ENTRA_GROUP]}
    fake.script = [httpx.Response(429, headers={"Retry-After": "7200"}, json={})]
    throttled = _requests("throttled")
    result = run(sqlite_session, conn)
    assert (result.outcome, result.reason) == ("failed", "throttled")
    assert result.retry_after_seconds == 7200
    assert members_of(sqlite_session, platform.id) == []
    state = sync_row(sqlite_session, conn)
    assert state.backoff_until - state.last_run_at >= timedelta(seconds=7200)
    assert _requests("throttled") == throttled + 1
    assert fake.sleeps == []
    # Backing off: not due until the wait has passed.
    assert sso_directory_sync.due(sqlite_session) == []
    later = sso_directory_sync.due(sqlite_session, now() + timedelta(hours=3))
    assert [s.connection_id for s, _ in later] == [conn.id]


def test_a_short_throttle_is_waited_out_and_retried(sqlite_session, fake):
    _, conn, platform, _ = entra_world(sqlite_session)
    oid = guid()
    ana = person(sqlite_session, conn, oid)
    fake.groups = {oid: [ENTRA_GROUP]}
    fake.script = [httpx.Response(429, headers={"Retry-After": "3"}, json={})]
    result = run(sqlite_session, conn)
    assert result.outcome == "ok"
    assert fake.sleeps == [3.0]
    assert members_of(sqlite_session, platform.id) == [ana.id]


def test_requests_are_paced(sqlite_session, fake, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "SSO_GROUP_SYNC_REQUESTS_PER_MINUTE", 60)
    _, conn, _, _ = entra_world(sqlite_session)
    oids = [guid() for _ in range(3)]
    for oid in oids:
        person(sqlite_session, conn, oid)
    fake.groups = {oid: [] for oid in oids}
    run(sqlite_session, conn)
    # Four requests a second apart at most: three waits, each under a second.
    assert len(fake.sleeps) == 3 and all(0 < s <= 1.0 for s in fake.sleeps)


def test_a_run_removing_too_many_is_held_until_an_owner_releases_it(
    sqlite_session, fake
):
    acme, conn, platform, boss = entra_world(sqlite_session)
    oids = [guid() for _ in range(5)]
    people = [person(sqlite_session, conn, oid) for oid in oids]
    for user in people:
        _member(sqlite_session, acme, platform, user)
    fake.groups = {oid: [] for oid in oids}  # a credential that sees no groups
    held = _runs("held", "removal_guard")
    result = run(sqlite_session, conn)
    assert (result.outcome, result.reason) == ("held", "removal_guard")
    assert result.removals_held == 5
    assert len(members_of(sqlite_session, platform.id)) == 5
    assert observations(sqlite_session, conn.id) == []
    assert _runs("held", "removal_guard") == held + 1
    (row,) = audits(sqlite_session, acme.id, "sso_directory_sync_held")
    assert row.result["removals"] == 5 and row.result["memberships"] == 5
    assert sso_directory.status(sync_row(sqlite_session, conn), conn)["state"] == "held"
    # Held again at the next run, audited once.
    run(sqlite_session, conn)
    assert len(audits(sqlite_session, acme.id, "sso_directory_sync_held")) == 1
    # Released: due at once, and the next run applies what it finds.
    sso_directory.release_guard(sqlite_session, conn, boss)
    assert (
        len(audits(sqlite_session, acme.id, "sso_directory_sync_guard_released")) == 1
    )
    assert [s.connection_id for s, _ in sso_directory_sync.due(sqlite_session)] == [
        conn.id
    ]
    result = run(sqlite_session, conn)
    assert result.outcome == "ok" and result.memberships_removed == 5
    assert members_of(sqlite_session, platform.id) == []
    assert sync_row(sqlite_session, conn).guard_released_at is None


def test_a_few_removals_are_not_held(sqlite_session, fake):
    acme, conn, platform, _ = entra_world(sqlite_session)
    oids = [guid() for _ in range(2)]
    for oid in oids:
        _member(sqlite_session, acme, platform, person(sqlite_session, conn, oid))
    fake.groups = {oid: [] for oid in oids}
    assert run(sqlite_session, conn).outcome == "ok"
    assert members_of(sqlite_session, platform.id) == []
    assert sso_directory_sync.guard_trips(3, 10) and not sso_directory_sync.guard_trips(
        2, 2
    )
    assert not sso_directory_sync.guard_trips(3, 20)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"groups_claim": "roles"}, "claim_not_groups"),
        ({"groups_enabled": False}, "groups_disabled"),
        ({"enabled": False}, "connection_disabled"),
        ({"preset": "generic"}, "provider_mismatch"),
    ],
)
def test_a_connection_that_cannot_be_synced_is_skipped_without_a_request(
    sqlite_session, fake, change, reason
):
    _, conn, platform, _ = entra_world(sqlite_session)
    oid = guid()
    person(sqlite_session, conn, oid)
    fake.groups = {oid: [ENTRA_GROUP]}
    for field, value in change.items():
        setattr(conn, field, value)
    sqlite_session.add(conn)
    sqlite_session.commit()
    skipped = _runs("skipped", reason)
    result = run(sqlite_session, conn)
    assert (result.outcome, result.reason) == ("skipped", reason)
    assert fake.requests == [] and members_of(sqlite_session, platform.id) == []
    assert _runs("skipped", reason) == skipped + 1
    state = sso_directory.status(sync_row(sqlite_session, conn), conn)
    assert state["reason"] == reason


def test_an_overage_or_a_malformed_answer_changes_nothing(sqlite_session, fake):
    acme, conn, platform, _ = entra_world(sqlite_session)
    oid = guid()
    ana = person(sqlite_session, conn, oid)
    _member(sqlite_session, acme, platform, ana)
    fake.groups = {oid: [ENTRA_GROUP]}
    fake.script = [
        httpx.Response(
            400, json={"error": {"code": "Directory_ResultSizeLimitExceeded"}}
        )
    ]
    assert run(sqlite_session, conn).outcome == "ok"
    fake.script = [httpx.Response(200, json={"value": ["ana@acme.test"]})]
    assert run(sqlite_session, conn).outcome == "ok"
    assert members_of(sqlite_session, platform.id) == [ana.id]
    states = [(o.state, o.applied) for o in observations(sqlite_session, conn.id)]
    assert states == [("overage", False), ("malformed", False)]
    rows = audits(sqlite_session, acme.id, "sso_group_sync")
    assert [r.details["claim_state"] for r in rows] == ["overage", "malformed"]


def test_a_refused_credential_reads_nobody(sqlite_session, fake):
    _, conn, _, _ = entra_world(sqlite_session)
    person(sqlite_session, conn, guid())
    fake.token_script = [httpx.Response(401, json={"error": "invalid_client"})]
    result = run(sqlite_session, conn)
    assert (result.outcome, result.reason) == ("failed", "token_refused")
    assert fake.reads() == []


def test_an_expired_token_is_asked_again_once(sqlite_session, fake):
    _, conn, platform, _ = entra_world(sqlite_session)
    oids = [guid(), guid()]
    for oid in oids:
        person(sqlite_session, conn, oid)
    fake.groups = {oid: [ENTRA_GROUP] for oid in oids}
    fake.script = [
        httpx.Response(200, json={"value": [ENTRA_GROUP]}),
        httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken"}}),
    ]
    result = run(sqlite_session, conn)
    assert result.outcome == "ok" and len(members_of(sqlite_session, platform.id)) == 2
    assert len(fake.token_forms) == 2


def test_a_secret_that_cannot_be_decrypted_fails_with_its_reason(
    sqlite_session, fake, monkeypatch
):
    _, conn, _, _ = entra_world(sqlite_session)
    other = Fernet.generate_key().decode()
    monkeypatch.setattr(crypto, "_configured_key", lambda: other)
    result = run(sqlite_session, conn)
    assert (result.outcome, result.reason) == ("failed", "credential_unreadable")
    assert fake.requests == []


def test_no_successful_run_for_too_long_is_stale_and_counted(sqlite_session, fake):
    _, conn, _, _ = entra_world(sqlite_session)
    run(sqlite_session, conn)
    state = sync_row(sqlite_session, conn)
    assert sso_directory.status(state, conn)["state"] == "ok"
    later = now() + timedelta(hours=25)
    assert sso_directory.status(state, conn, later) == {
        "state": "stale",
        "reason": "no_successful_run",
    }
    assert sso_directory_sync.stale_count(sqlite_session, later) == 1
    assert sso_directory_sync.stale_count(sqlite_session) == 0
    sso_directory_sync.sync_due(sqlite_session, later)
    gauge = REGISTRY.get_sample_value("fabrique_sso_group_sync_stale_connections")
    assert gauge is not None


def test_a_cycle_runs_under_its_lock_and_is_counted(sqlite_session, fake):
    _, conn, _, _ = entra_world(sqlite_session)
    bind = sqlite_session.get_bind()
    cycles = REGISTRY.get_sample_value(
        "fabrique_sso_group_sync_cycles_total", {"outcome": "ok"}
    )
    assert asyncio.run(sso_directory_sync.sync_once(bind)) == 1
    assert sync_row(sqlite_session, conn).last_outcome == "ok"
    after = REGISTRY.get_sample_value(
        "fabrique_sso_group_sync_cycles_total", {"outcome": "ok"}
    )
    assert after == cycles + 1
    with locks.held(bind, locks.SSO_DIRECTORY_SYNC) as mine:
        assert mine
        assert asyncio.run(sso_directory_sync.sync_once(bind)) is None


def test_the_interval_at_zero_turns_every_sync_off(sqlite_session, fake, monkeypatch):
    from config import settings

    entra_world(sqlite_session)
    monkeypatch.setattr(settings, "SSO_GROUP_SYNC_INTERVAL_MINUTES", 0)
    assert sso_directory_sync.due(sqlite_session) == []
