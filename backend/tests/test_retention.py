"""
The janitor's retention (issue #328): what it deletes, and what it keeps.

The statements run over a plain ``sqlite3`` connection to a database the
models created, the way the janitor runs them over psycopg2.

- Delivered outbox events older than the setting go; pending and failed stay.
- A superseded run version older than the setting goes with its
  verifications; the latest version and a version a person decided on stay.
  A batch is one transaction: a decision recorded after the runs were picked
  keeps its run (the guards are checked again), and a failure rolls the
  batch back with the verifications in place.
- KPI turn rows outside the audit chain go; a chained row is never deleted
  and is counted as kept.
- Task events of closed sprints go; an open sprint's stay.
- ``0`` keeps everything, and a malformed setting keeps the default.
- Personal notifications (issue #683) go after the setting, read or not,
  and at once for a person no longer a member of the company; their setting
  is never unbounded (``0`` keeps 90, over 365 is cut to 365).
"""

import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from models import (
    AuditLog,
    Company,
    CompanyMember,
    IdempotencyKey,
    OutboxEvent,
    Sprint,
    TaskEvent,
    User,
)
from models.agent_run import AgentRun, AgentRunApproval, Verification
from models.notification import PersonalNotification
from sqlmodel import Session, SQLModel, create_engine, select

from janitor import heartbeat, retention

NOW = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)
OLD = (NOW - timedelta(days=40)).replace(tzinfo=None)
RECENT = (NOW - timedelta(days=2)).replace(tzinfo=None)


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "retention.db"
    engine = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        company = Company(company_name="Retention")
        session.add(company)
        session.commit()
        session.refresh(company)
        yield session, company.id, path


def _apply(path, **days):
    conn = sqlite3.connect(path)
    try:
        return retention.apply(conn, days, now=NOW)
    finally:
        conn.close()


def _count(session, model, *where):
    session.expire_all()
    return len(session.exec(select(model).where(*where)).all())


def test_delivered_outbox_events_go_after_the_setting(db):
    session, _, path = db
    rows = [
        ("completed", OLD),
        ("completed", RECENT),
        ("pending", OLD),
        ("failed", OLD),
    ]
    for status, processed_at in rows:
        session.add(
            OutboxEvent(
                aggregate_type="x",
                aggregate_id="1",
                event_type="nats_publish",
                payload={},
                status=status,
                processed_at=processed_at,
            )
        )
    session.commit()

    report = _apply(path, RETENTION_OUTBOX_DAYS=7)

    assert report["outbox_events"] == 1
    left = sorted(
        (e.status, e.processed_at == RECENT)
        for e in session.exec(select(OutboxEvent)).all()
    )
    assert left == [("completed", True), ("failed", False), ("pending", False)]


def _run(session, company_id, ref, version, ingested_at):
    run = AgentRun(
        company_id=company_id,
        external_ref=ref,
        version=version,
        producer="le-fabrique-task-worker",
        artifact_digest="d",
        artifact_size=1,
        ingested_at=ingested_at,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    session.add(
        Verification(
            company_id=company_id, agent_run_id=run.id, verdict="verified", checks=[]
        )
    )
    session.commit()
    return run


def test_superseded_run_versions_go_and_the_evidence_of_record_stays(db):
    session, company_id, path = db
    old_v1 = _run(session, company_id, "task-1", 1, OLD).id
    _run(session, company_id, "task-1", 2, OLD)  # latest: kept however old
    recent_v1 = _run(session, company_id, "task-2", 1, RECENT)
    _run(session, company_id, "task-2", 2, RECENT)
    decided_v1 = _run(session, company_id, "task-3", 1, OLD)
    _run(session, company_id, "task-3", 2, OLD)
    session.add(
        AgentRunApproval(
            company_id=company_id,
            agent_run_id=decided_v1.id,
            decision="rejected",
            approver_name="a manager",
        )
    )
    session.commit()

    report = _apply(path, RETENTION_AGENT_RUNS_DAYS=30)

    assert report["agent_runs"] == 1
    remaining = {r.id for r in session.exec(select(AgentRun)).all()}
    assert old_v1 not in remaining
    assert {recent_v1.id, decided_v1.id} <= remaining and len(remaining) == 5
    assert _count(session, Verification, Verification.agent_run_id == old_v1) == 0
    assert _count(session, Verification) == 5


def _superseded_pair(session, company_id, ref):
    old = _run(session, company_id, ref, 1, OLD).id
    _run(session, company_id, ref, 2, OLD)
    return old


def test_a_decision_recorded_after_the_runs_were_picked_keeps_its_run(db, monkeypatch):
    session, company_id, path = db
    commented = _superseded_pair(session, company_id, "task-1")
    plain = _superseded_pair(session, company_id, "task-2")
    original = retention._execute
    picked = []

    def comment_right_after_the_pick(conn, statement, params=()):
        cursor = original(conn, statement, params)
        if not picked and "ORDER BY r.id LIMIT" in statement:
            picked.append(statement)
            # A Manager's comment that committed before the batch locked the runs.
            original(
                conn,
                "INSERT INTO review_comments (company_id, agent_run_id, side, body, "
                "author_name, created_at) VALUES (%s, %s, 'new', 'keep', 'a manager', %s)",
                (company_id, commented, OLD.isoformat(sep=" ")),
            )
        return cursor

    monkeypatch.setattr(retention, "_execute", comment_right_after_the_pick)
    report = _apply(path, RETENTION_AGENT_RUNS_DAYS=30)

    assert picked and report["agent_runs"] == 1
    remaining = {r.id for r in session.exec(select(AgentRun)).all()}
    assert commented in remaining and plain not in remaining
    assert _count(session, Verification, Verification.agent_run_id == commented) == 1


def test_a_batch_that_fails_keeps_the_verifications_with_their_runs(db, monkeypatch):
    session, company_id, path = db
    old = _superseded_pair(session, company_id, "task-1")
    original = retention._execute

    def parent_delete_fails(conn, statement, params=()):
        if statement.startswith("DELETE FROM agent_runs"):
            raise sqlite3.IntegrityError("FOREIGN KEY constraint failed")
        return original(conn, statement, params)

    monkeypatch.setattr(retention, "_execute", parent_delete_fails)
    with pytest.raises(sqlite3.IntegrityError):
        _apply(path, RETENTION_AGENT_RUNS_DAYS=30)

    session.expire_all()
    assert old in {r.id for r in session.exec(select(AgentRun)).all()}
    assert _count(session, Verification, Verification.agent_run_id == old) == 1
    assert _count(session, Verification) == 2


def test_retention_refuses_a_connection_in_autocommit():
    class Autocommit:
        autocommit = True

        def rollback(self):
            raise AssertionError("nothing to roll back")

    with pytest.raises(ValueError, match="autocommit"):
        retention.apply(Autocommit(), {"RETENTION_AGENT_RUNS_DAYS": 30}, now=NOW)


def _turn(session, company_id, action, created_at, chain_seq=None):
    row = AuditLog(
        company_id=company_id,
        action=action,
        details={"role": "Developer"},
        created_at=created_at,
        chain_seq=chain_seq,
    )
    session.add(row)
    session.commit()
    return row


def test_kpi_turns_outside_the_chain_go_and_the_chain_is_never_touched(db):
    session, company_id, path = db
    unchained = _turn(session, None, "execute_task", OLD).id
    chained = _turn(session, company_id, "qa_review", OLD, chain_seq=1).id
    _turn(session, None, "execute_task", RECENT)
    other_action = _turn(session, None, "burn_engram", OLD).id

    report = _apply(path, RETENTION_KPI_TURNS_DAYS=30)

    assert report["kpi_turns"] == 1 and report["kpi_turns_kept_for_chain"] == 1
    ids = {r.id for r in session.exec(select(AuditLog)).all()}
    assert unchained not in ids
    assert {chained, other_action} <= ids and len(ids) == 3


def test_a_turn_a_run_points_at_is_kept(db):
    session, company_id, path = db
    turn = _turn(session, None, "execute_task", OLD)
    run = _run(session, company_id, "task-9", 1, RECENT)
    run.audit_log_id = turn.id
    session.add(run)
    session.commit()

    assert _apply(path, RETENTION_KPI_TURNS_DAYS=30)["kpi_turns"] == 0


def test_task_events_are_never_deleted_whatever_the_settings(db):
    """Each task event is a link of its task's hash chain (issue #766).

    ``RETENTION_GLASSROOM_DAYS`` deleted those of closed sprints without
    looking at the chains; it is gone, and setting it deletes nothing.
    """
    session, company_id, path = db
    for status in ("completed", "cancelled", "active"):
        sprint = Sprint(company_id=company_id, sprint_name=status, status=status)
        session.add(sprint)
        session.commit()
        session.refresh(sprint)
        for created_at in (OLD, RECENT):
            session.add(
                TaskEvent(
                    company_id=company_id,
                    sprint_id=sprint.id,
                    event_type="moved",
                    created_at=created_at,
                )
            )
    session.commit()

    report = _apply(path, RETENTION_GLASSROOM_DAYS=30, RETENTION_AGENT_RUNS_DAYS=30)

    assert "task_events" not in report
    assert _count(session, TaskEvent) == 6


def test_a_run_version_a_task_event_points_at_is_kept(db):
    """A superseded version named by a chained event, directly or through its
    verification, is evidence of record (issue #766)."""
    session, company_id, path = db
    sprint = Sprint(company_id=company_id, sprint_name="s", status="completed")
    session.add(sprint)
    session.commit()
    session.refresh(sprint)
    by_run = _run(session, company_id, "task-1", 1, OLD)
    _run(session, company_id, "task-1", 2, OLD)
    by_verification = _run(session, company_id, "task-2", 1, OLD)
    _run(session, company_id, "task-2", 2, OLD)
    free = _run(session, company_id, "task-3", 1, OLD)
    _run(session, company_id, "task-3", 2, OLD)
    verification = session.exec(
        select(Verification).where(Verification.agent_run_id == by_verification.id)
    ).one()
    session.add(
        TaskEvent(
            company_id=company_id,
            sprint_id=sprint.id,
            event_type="verified",
            run_id=by_run.id,
            created_at=OLD,
        )
    )
    session.add(
        TaskEvent(
            company_id=company_id,
            sprint_id=sprint.id,
            event_type="verified",
            verification_id=verification.id,
            created_at=OLD,
        )
    )
    session.commit()
    ids = (by_run.id, by_verification.id, free.id)

    report = _apply(path, RETENTION_AGENT_RUNS_DAYS=30)

    assert report["agent_runs"] == 1
    session.expire_all()
    assert session.get(AgentRun, ids[0]) is not None
    assert session.get(AgentRun, ids[1]) is not None
    assert session.get(AgentRun, ids[2]) is None


def test_a_removed_setting_still_set_is_named_for_a_warning():
    assert retention.ignored_settings({"RETENTION_GLASSROOM_DAYS": "90"}) == [
        "RETENTION_GLASSROOM_DAYS"
    ]
    assert retention.ignored_settings({"RETENTION_GLASSROOM_DAYS": "0"}) == []
    assert retention.ignored_settings({"RETENTION_GLASSROOM_DAYS": "soon"}) == []
    assert retention.ignored_settings({}) == []


# The only code allowed to delete task events, and why. Deleting a link
# breaks a chain; deleting every event of a sprint at once removes whole
# chains and leaves no gap.
WHOLE_CHAIN_DELETES = {
    # A sprint with no evidence (only the System's bookkeeping events) is
    # deleted with all its events: ``evidence_of`` refuses otherwise.
    "app/services/loop/sprint_archive.py",
}


def test_no_code_deletes_task_events():
    """A static guard: nothing in the backend issues a DELETE on task events,
    except a whole-chain delete listed above with its reason."""
    backend = Path(__file__).resolve().parents[1]
    offenders = {
        str(path.relative_to(backend))
        for folder in ("app", "janitor")
        for path in (backend / folder).rglob("*.py")
        if re.search(r"DELETE\s+FROM\s+task_events", path.read_text(), re.IGNORECASE)
        or re.search(r"delete\(\s*TaskEvent\b", path.read_text())
    }
    assert offenders == WHOLE_CHAIN_DELETES


def test_zero_keeps_everything(db):
    session, company_id, path = db
    _turn(session, None, "execute_task", OLD)
    _run(session, company_id, "task-1", 1, OLD)
    _run(session, company_id, "task-1", 2, OLD)

    report = _apply(
        path,
        RETENTION_OUTBOX_DAYS=0,
        RETENTION_AGENT_RUNS_DAYS=0,
        RETENTION_KPI_TURNS_DAYS=0,
    )

    assert set(report.values()) == {0}
    assert _count(session, AgentRun) == 2 and _count(session, AuditLog) == 1


def test_settings_come_from_the_environment_with_safe_defaults():
    days = retention.settings_from_env(
        {"RETENTION_AGENT_RUNS_DAYS": "90", "RETENTION_KPI_TURNS_DAYS": "soon"}
    )
    assert days == {
        "RETENTION_OUTBOX_DAYS": 7,
        "RETENTION_AGENT_RUNS_DAYS": 90,
        "RETENTION_KPI_TURNS_DAYS": 0,
        "RETENTION_NOTIFICATIONS_DAYS": 90,
    }
    assert (
        retention.settings_from_env({"RETENTION_OUTBOX_DAYS": "-3"})[
            "RETENTION_OUTBOX_DAYS"
        ]
        == 0
    )


def test_personal_notifications_go_after_the_setting_and_when_the_person_left(db):
    session, company_id, path = db
    users = []
    for label in ("stays", "left"):
        user = User(email=f"{label}@example.com", full_name=label, password_hash="x")
        session.add(user)
        session.commit()
        users.append(user.id)
    stays, left = users
    session.add(CompanyMember(company_id=company_id, user_id=stays, human_role="Owner"))
    for user_id, created_at, read in (
        (stays, OLD - timedelta(days=60), True),
        (stays, OLD - timedelta(days=60), False),
        (stays, RECENT, False),
        (left, RECENT, False),
    ):
        session.add(
            PersonalNotification(
                user_id=user_id,
                company_id=company_id,
                kind="review_requested",
                subject_type="task",
                subject_id=1,
                created_at=created_at,
                read_at=created_at if read else None,
            )
        )
    session.commit()

    # 0 does not mean "keep everything" here: the default (90 days) applies.
    report = _apply(path, RETENTION_NOTIFICATIONS_DAYS=0)

    assert report["personal_notifications"] == 3
    (kept,) = session.exec(select(PersonalNotification)).all()
    assert (kept.user_id, kept.created_at) == (stays, RECENT)


def test_the_notification_setting_is_never_unbounded():
    def days(value):
        return retention.settings_from_env({"RETENTION_NOTIFICATIONS_DAYS": value})[
            "RETENTION_NOTIFICATIONS_DAYS"
        ]

    assert days("30") == 30
    assert days("0") == days("-4") == days("soon") == 90
    assert days("10000") == retention.NOTIFICATIONS_MAX_DAYS == 365


# The janitor's connection: no password, no start (issue found in PR #675).


def test_the_janitor_refuses_to_start_without_a_database_password(monkeypatch):
    """WHEN POSTGRES_PASSWORD is unset THE janitor SHALL refuse to start with
    an error naming the variable, instead of a known placeholder password."""
    from janitor import main

    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(main.MissingDatabasePassword, match="POSTGRES_PASSWORD"):
        main.database_password()


@pytest.mark.parametrize("blank", ["", "   "])
def test_the_janitor_refuses_a_blank_database_password(monkeypatch, blank):
    from janitor import main

    monkeypatch.setenv("POSTGRES_PASSWORD", blank)
    with pytest.raises(main.MissingDatabasePassword):
        main.database_password()


def test_the_janitor_never_connects_without_a_password(monkeypatch):
    """No connection is attempted, so no default can reach the database."""
    from janitor import main

    calls = []
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    monkeypatch.setattr(main.psycopg2, "connect", lambda **kw: calls.append(kw))
    with pytest.raises(main.MissingDatabasePassword):
        main.get_db_connection()
    assert calls == []


def test_the_janitor_connects_with_the_password_it_is_given(monkeypatch):
    from janitor import main

    given = "pw-" + "from-the-environment"
    calls = []
    monkeypatch.setenv("POSTGRES_PASSWORD", given)
    monkeypatch.setattr(main.psycopg2, "connect", lambda **kw: calls.append(kw))
    main.get_db_connection()
    assert calls[0]["password"] == given


def test_the_janitor_startup_exits_with_a_clear_message(monkeypatch, caplog):
    """The check runs before the daily loop, whose errors are only logged."""
    from janitor import main

    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(SystemExit) as exited:
        main.check_configuration()
    assert exited.value.code == 1
    assert "POSTGRES_PASSWORD" in caplog.text


def test_the_heartbeat_says_what_the_last_cycle_did(tmp_path):
    path, day = tmp_path / "heartbeat.json", 86400

    def problem(now):
        return heartbeat.problem(path, now=now, interval=day)

    assert "no cycle recorded" in problem(0)
    heartbeat.started(path, now=0)
    assert problem(60) is None
    assert "has run for more than" in problem(heartbeat.MAX_CYCLE_SECONDS + 1)
    heartbeat.finished(True, path, now=100)
    assert problem(100 + day) is None
    assert "overdue" in problem(101 + day + heartbeat.OVERDUE_MARGIN_SECONDS)
    heartbeat.finished(False, path, now=100)
    assert "failed" in problem(101)


def test_a_failed_cycle_is_tried_again_soon(monkeypatch):
    monkeypatch.delenv("JANITOR_INTERVAL_SECONDS", raising=False)
    assert heartbeat.pause_seconds(True) == 86400
    assert heartbeat.pause_seconds(False) == heartbeat.RETRY_SECONDS
    monkeypatch.setenv("JANITOR_INTERVAL_SECONDS", "10")
    assert heartbeat.pause_seconds(False) == 10


def test_a_stored_result_goes_a_day_after_its_creation(db):
    session, company_id, path = db
    ages = {"young": timedelta(hours=23), "old": timedelta(hours=25)}
    for name, age in ages.items():
        session.add(
            IdempotencyKey(
                caller=1,
                endpoint="start_sprint",
                key_hash=name,
                request_hash="r",
                company_id=company_id,
                result={},
                created_at=(NOW - age).replace(tzinfo=None),
            )
        )
    session.commit()
    assert _apply(path)["idempotency_keys"] == 1
    session.expire_all()
    assert session.exec(select(IdempotencyKey.key_hash)).all() == ["young"]
