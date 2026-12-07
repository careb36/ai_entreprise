"""The directory group sync, off the sign-in path (issue #716;
``docs/design/sso-group-sync.md``).

``run_syncs`` is a background loop; each cycle runs under the lock
``sso-directory-sync``, one replica at a time, and runs every connection that
is due (``due``: enabled, not run for ``SSO_GROUP_SYNC_INTERVAL_MINUTES``, not
backing off). The sign-in never calls any of it.

``run_connection`` does one connection in two phases:

1. **Read.** Up to ``MAX_PEOPLE`` people (members of the connection's company
   with an identity on it and a directory id, after the cursor) are read
   through ``sso_directory_reader``. Any failure ends the run here, before
   anything is applied: the run is ``failed`` with the adapter's named
   reason, counted, and the connection backs off (``backoff``). A failure
   changes nothing.
2. **Apply.** If the run would remove more than ``GUARD_RATIO`` of the
   memberships in the connection's mapped teams (and at least
   ``GUARD_MIN``), it is ``held`` instead (``removal_guard``), audited, until
   an Owner releases the guard (``sso_directory.release_guard``). Otherwise
   each person is applied in a short transaction of their own, under the
   same ``sso-groups`` lock as their sign-in, through
   ``sso_group_sync.evaluate_for`` and ``record``: the same rules, periods
   and ``sso_group_sync`` audit row as a sign-in, with the sync as the actor.
   A person whose newer observation was applied after the read is skipped
   (``stale_read``); an unchanged reading that changes nothing is not written
   again.

Each run leaves one ``sso_directory_sync_runs`` row and updates the
connection's scheduling state; a run that starts failing, recovers or is held
writes an audit row. Runs, requests, memberships, cycles and stale
connections are counted for ``/metrics`` (``sso_metrics``); a failed run is
also a failed periodic SSO re-check (``fabrique_sso_recheck_failures_total``,
issue #684).
"""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from logging_config import setup_logger
from models import (
    CompanyMember,
    SsoConnection,
    SsoDirectorySync,
    SsoDirectorySyncRun,
    SsoGroupObservation,
    SsoIdentity,
    Team,
    TeamMember,
)
from sqlalchemy import or_
from sqlmodel import Session, select

from services.platform import directory_client, locks, sso_directory, sso_metrics
from services.platform import sso_directory_reader as reader
from services.platform import sso_group_sync as groups
from services.platform import sso_groups as rules
from services.platform.agent_service import AgentService

logger = setup_logger("fabrique-sso-directory-sync")

WAKE_SECONDS = 300
MAX_PEOPLE = 2000
GUARD_RATIO = 0.2  # Okta's import safeguard default
GUARD_MIN = 3
BACKOFF_BASE = timedelta(minutes=5)
BACKOFF_MAX = timedelta(hours=6)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _settings():
    from config import settings

    return settings


@dataclass(frozen=True)
class Person:
    user_id: int
    subject: str
    directory_id: str


@dataclass
class Tally:
    people_read: int = 0
    people_applied: int = 0
    people_unchanged: int = 0
    people_skipped: int = 0
    people_absent: int = 0
    memberships_added: int = 0
    memberships_removed: int = 0
    removals_held: int = 0
    requests: int = 0
    retry_after: float | None = None
    readings: list = field(default_factory=list)


def backoff(failures: int, retry_after: float | None = None) -> timedelta:
    """How long a connection waits after *failures* failed runs in a row:
    doubling from ``BACKOFF_BASE`` to ``BACKOFF_MAX``, with ±25% jitter, and
    never less than the provider's ``Retry-After``."""
    steps = max(0, min(failures, 16) - 1)
    base = min(BACKOFF_MAX, BACKOFF_BASE * (2**steps))
    jitter = 0.75 + secrets.randbelow(501) / 1000  # 0.75 to 1.25
    wait = min(BACKOFF_MAX, base * jitter)
    if retry_after is not None:
        wait = max(wait, timedelta(seconds=retry_after))
    return wait


def guard_trips(removals: int, current: int) -> bool:
    """Whether *removals* out of *current* memberships is too many at once."""
    return removals >= GUARD_MIN and removals > GUARD_RATIO * current


def due(session: Session, now: datetime | None = None) -> list[tuple]:
    """The enabled syncs to run now, with their connections."""
    every = sso_directory.interval()
    if every is None:
        return []
    now = now or _now()
    return list(
        session.exec(
            select(SsoDirectorySync, SsoConnection)
            .join(SsoConnection, SsoConnection.id == SsoDirectorySync.connection_id)
            .where(
                SsoDirectorySync.enabled == True,
                or_(
                    SsoDirectorySync.last_run_at.is_(None),
                    SsoDirectorySync.last_run_at <= now - every,
                    # An Owner released the removal guard: run it now.
                    SsoDirectorySync.guard_released_at > SsoDirectorySync.last_run_at,
                ),
                or_(
                    SsoDirectorySync.backoff_until.is_(None),
                    SsoDirectorySync.backoff_until <= now,
                ),
            )
            .order_by(SsoDirectorySync.last_run_at, SsoDirectorySync.id)
        ).all()
    )


def people(session: Session, conn: SsoConnection, after: int) -> list[Person]:
    """Who the run reads: members of the company with an identity on *conn*
    and a directory id, after the cursor, by account id."""
    rows = session.exec(
        select(SsoIdentity.user_id, SsoIdentity.subject, SsoIdentity.directory_id)
        .join(
            CompanyMember,
            (CompanyMember.user_id == SsoIdentity.user_id)
            & (CompanyMember.company_id == conn.company_id),
        )
        .where(
            SsoIdentity.connection_id == conn.id,
            SsoIdentity.issuer == conn.issuer,
            SsoIdentity.directory_id.is_not(None),
            SsoIdentity.user_id > after,
        )
        .order_by(SsoIdentity.user_id)
        .limit(MAX_PEOPLE)
    ).all()
    return [Person(u, s, d) for u, s, d in rows]


def skip_reason(session: Session, conn: SsoConnection, sync: SsoDirectorySync):
    """Why the sync cannot run for *conn* now, or ``None``."""
    if not conn.enabled:
        return "connection_disabled"
    if sync.provider != conn.preset or conn.preset not in sso_directory.PROVIDERS:
        return "provider_mismatch"
    if not conn.groups_enabled:
        return "groups_disabled"
    if conn.preset == "entra" and conn.groups_claim != rules.DEFAULT_CLAIM:
        return "claim_not_groups"
    if not groups.mappings_of(session, conn.id):
        return "no_mappings"
    return None


def mapped_memberships(session: Session, conn: SsoConnection) -> int:
    """The memberships in the SSO-managed teams of the company *conn* maps."""
    team_ids = {p.team_id for p in groups.mappings_of(session, conn.id)}
    if not team_ids:
        return 0
    return len(
        session.exec(
            select(TeamMember.id)
            .join(Team, Team.id == TeamMember.team_id)
            .where(
                TeamMember.team_id.in_(team_ids),
                Team.company_id == conn.company_id,
                Team.membership_source == "sso",
            )
        ).all()
    )


def last_directory(session: Session, conn_id: int, user_id: int):
    """The person's latest directory observation, applied or not."""
    return session.exec(
        select(SsoGroupObservation)
        .where(
            SsoGroupObservation.connection_id == conn_id,
            SsoGroupObservation.user_id == user_id,
            SsoGroupObservation.source == groups.DIRECTORY_SYNC,
        )
        .order_by(SsoGroupObservation.observed_at.desc(), SsoGroupObservation.id.desc())
    ).first()


def _skips(skipped) -> list[tuple]:
    return sorted((s.get("team_id") or 0, s.get("reason")) for s in skipped or [])


def _unchanged(last, reading: rules.ClaimReading, outcome: rules.Outcome) -> bool:
    """Whether this reading repeats the person's last directory observation:
    no change to make, and the same state, hash, matches and skips. A repeat
    is not written again (nor audited again: an exclusion or an overage is
    recorded when it starts, not every hour)."""
    return (
        last is not None
        and not outcome.add
        and not outcome.remove
        and (last.state, last.values_sha256, sorted(last.matched_values or []))
        == (reading.state, reading.sha256, outcome.matched)
        and _skips(last.skipped) == _skips(outcome.skipped)
    )


def apply_person(
    session: Session,
    conn: SsoConnection,
    provider: str,
    person: Person,
    reading: rules.ClaimReading,
    read_at: datetime,
    tally: Tally,
) -> None:
    """Apply one person's reading in a transaction of its own (committed)."""
    company_id, user_id = conn.company_id, person.user_id
    locks.in_transaction(session, locks.SSO_GROUPS, f"{company_id}:{user_id}")
    newest = groups.newest_applied_at(session, conn.id, user_id)
    if newest is not None and newest > read_at:
        tally.people_skipped += 1  # stale_read: a newer state was applied
        session.rollback()
        return
    outcome, infos = groups.evaluate_for(session, conn, user_id, reading)
    if any(s["reason"] == rules.NOT_A_MEMBER for s in outcome.skipped):
        tally.people_skipped += 1  # left the company since the read
        session.rollback()
        return
    if reading.state == rules.ABSENT:
        tally.people_absent += 1
        outcome.skipped.append({"team_id": None, "reason": rules.NOT_IN_DIRECTORY})
    if _unchanged(last_directory(session, conn.id, user_id), reading, outcome):
        tally.people_unchanged += 1
        session.rollback()
        return
    groups.record(
        session,
        conn,
        user_id,
        reading,
        outcome,
        infos,
        source=groups.DIRECTORY_SYNC,
        by=groups.directory_actor(conn.id),
        observed_at=read_at,
        details={
            "issuer": conn.issuer,
            "subject": person.subject,
            "provider": provider,
            "read_at": read_at.isoformat(),
        },
    )
    session.commit()
    if outcome.add or outcome.remove:
        tally.people_applied += 1
    elif reading.state != rules.ABSENT:
        tally.people_unchanged += 1
    tally.memberships_added += len(outcome.add)
    tally.memberships_removed += len(outcome.remove)


def _audit(session: Session, conn: SsoConnection, action: str, **result) -> None:
    AgentService().audit_interaction(
        session=session,
        company_id=conn.company_id,
        interaction_id=f"sso-directory:{conn.company_id}",
        agent_id=groups.directory_actor(conn.id),
        action=action,
        details={"company_id": conn.company_id, "connection_id": conn.id},
        result=result,
        decision_signature=None,
        cost_tokens=0,
        commit=False,
    )


def finish(
    session: Session,
    sync: SsoDirectorySync,
    conn: SsoConnection,
    tally: Tally,
    *,
    started: datetime,
    outcome: str,
    reason: str,
    cursor: int | None = None,
) -> SsoDirectorySyncRun:
    """Record the run and the connection's new state, audit a change of
    state, count it; commits."""
    now = _now()
    retry = int(tally.retry_after) if tally.retry_after is not None else None
    run = SsoDirectorySyncRun(
        company_id=conn.company_id,
        connection_id=conn.id,
        provider=sync.provider,
        started_at=started,
        finished_at=now,
        outcome=outcome,
        reason=reason,
        people_read=tally.people_read,
        people_applied=tally.people_applied,
        people_unchanged=tally.people_unchanged,
        people_skipped=tally.people_skipped,
        people_absent=tally.people_absent,
        memberships_added=tally.memberships_added,
        memberships_removed=tally.memberships_removed,
        removals_held=tally.removals_held,
        requests=tally.requests,
        retry_after_seconds=retry,
    )
    session.add(run)
    before = sync.last_outcome
    sync.last_run_at, sync.last_outcome, sync.last_reason = started, outcome, reason
    if outcome == "ok":
        sync.last_ok_at, sync.failures, sync.backoff_until = now, 0, None
        sync.guard_released_by = sync.guard_released_at = None
        if cursor is not None:
            sync.cursor_user_id = cursor
    elif outcome == "failed":
        sync.failures += 1
        sync.backoff_until = now + backoff(sync.failures, tally.retry_after)
    session.add(sync)
    session.flush()
    if outcome == "failed" and before != "failed":
        _audit(session, conn, "sso_directory_sync_failed", reason=reason, run_id=run.id)
    elif outcome == "ok" and before == "failed":
        _audit(session, conn, "sso_directory_sync_recovered", run_id=run.id)
    elif outcome == "held" and before != "held":
        _audit(
            session,
            conn,
            "sso_directory_sync_held",
            reason=reason,
            run_id=run.id,
            removals=tally.removals_held,
            memberships=mapped_memberships(session, conn),
        )
    session.commit()
    sso_metrics.record_sync_run(run.provider, outcome, reason)
    if outcome == "failed":
        sso_metrics.record_recheck_failure("directory", run.provider, reason)
    sso_metrics.record_sync_memberships(
        tally.memberships_added, tally.memberships_removed
    )
    return run


def _read_all(session, sync, conn, tally) -> tuple[list[Person], str | None]:
    """Phase 1: every reading, or the named reason the run failed."""
    try:
        creds = sso_directory.credentials(sync)
    except sso_directory.CredentialUnreadable:
        return [], "credential_unreadable"
    batch = people(session, conn, sync.cursor_user_id)
    if not batch and sync.cursor_user_id:
        batch = people(session, conn, 0)  # past the end: from the start
    mapped = {p.group_value for p in groups.mappings_of(session, conn.id)}
    directory = reader.Reader(
        sync.provider,
        conn.tenant,
        creds,
        timeout=float(_settings().SSO_HTTP_TIMEOUT_SECONDS),
        per_minute=int(_settings().SSO_GROUP_SYNC_REQUESTS_PER_MINUTE),
    )
    session.rollback()  # no transaction stays open while the directory answers
    try:
        for person in batch:
            reading = directory.read(person.directory_id, mapped)
            tally.readings.append((person, reading, _now()))
            tally.people_read += 1
    except directory_client.DirectoryError as exc:
        tally.requests, tally.retry_after = directory.requests, directory.retry_after
        return batch, exc.reason
    tally.requests = directory.requests
    return batch, None


def run_connection(
    session: Session, sync: SsoDirectorySync, conn: SsoConnection
) -> SsoDirectorySyncRun:
    """One run of one connection; never raises for the directory's failures."""
    started, tally = _now(), Tally()
    reason = skip_reason(session, conn, sync)
    if reason is not None:
        return finish(
            session,
            sync,
            conn,
            tally,
            started=started,
            outcome="skipped",
            reason=reason,
        )
    provider = sync.provider
    try:
        batch, failure = _read_all(session, sync, conn, tally)
        if failure is not None:
            tally.readings.clear()  # a failure changes nothing
            return finish(
                session,
                sync,
                conn,
                tally,
                started=started,
                outcome="failed",
                reason=failure,
            )
        removals = sum(
            len(groups.evaluate_for(session, conn, person.user_id, reading)[0].remove)
            for person, reading, _ in tally.readings
        )
        if guard_trips(removals, mapped_memberships(session, conn)) and (
            sync.guard_released_at is None
        ):
            tally.removals_held = removals
            session.rollback()
            return finish(
                session,
                sync,
                conn,
                tally,
                started=started,
                outcome="held",
                reason="removal_guard",
            )
        session.rollback()
        for person, reading, read_at in tally.readings:
            apply_person(session, conn, provider, person, reading, read_at, tally)
    except Exception as exc:  # noqa: BLE001 - A broken run is recorded, never raised.
        session.rollback()
        logger.warning(
            "Directory sync of connection %s failed: %s", conn.id, type(exc).__name__
        )
        return finish(
            session,
            sync,
            conn,
            tally,
            started=started,
            outcome="failed",
            reason="error",
        )
    cursor = batch[-1].user_id if len(batch) >= MAX_PEOPLE else 0
    return finish(
        session,
        sync,
        conn,
        tally,
        started=started,
        outcome="ok",
        reason="applied",
        cursor=cursor,
    )


def stale_count(session: Session, now: datetime | None = None) -> int:
    """How many enabled syncs have had no successful run for too long,
    whether they are failing, held, skipped or not running at all."""
    cutoff = (now or _now()) - sso_directory.stale_after()
    rows = session.exec(
        select(SsoDirectorySync).where(SsoDirectorySync.enabled == True)
    ).all()
    return sum(1 for sync in rows if (sync.last_ok_at or sync.created_at) < cutoff)


def sync_due(session: Session, now: datetime | None = None) -> int:
    """Run every connection that is due; how many ran."""
    ran = 0
    for sync, conn in due(session, now):
        run_connection(session, sync, conn)
        ran += 1
    sso_metrics.set_stale_connections(stale_count(session, now))
    return ran


def _cycle(engine) -> int:
    with Session(engine) as session:
        return sync_due(session)


async def sync_once(engine) -> int | None:
    """One cycle under its lock: how many connections ran, or ``None`` when
    another replica holds the lock or the cycle failed (counted, logged,
    never raised)."""
    try:
        done = await asyncio.to_thread(
            locks.run_exclusive, engine, locks.SSO_DIRECTORY_SYNC, _cycle, engine
        )
    except Exception as exc:  # noqa: BLE001 - Keep the loop alive.
        sso_metrics.record_sync_cycle(ok=False)
        logger.warning("Directory group sync cycle failed: %s", type(exc).__name__)
        return None
    if done is None:
        return None
    sso_metrics.record_sync_cycle(ok=True)
    if done:
        logger.info("Directory group sync ran %s connection(s)", done)
    return done


async def run_syncs(engine) -> None:
    """Background loop: sync the connections that are due, one replica at a time."""
    logger.info("Directory group sync started (every %ss)", WAKE_SECONDS)
    while True:
        await asyncio.sleep(WAKE_SECONDS)
        await sync_once(engine)
