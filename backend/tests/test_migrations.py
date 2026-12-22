"""The schema's version (``app/migrations.py``, ``backend/alembic/``): the
migrations build the models' schema from nothing and the two agree; a
database created by the old startup path (tables present, columns missing)
is converged, not rebuilt; the backend refuses a database that is not at
head and names both versions; ``DB_AUTO_UPGRADE`` runs the migrations first.
On a SQLite file: the migration is dialect-neutral where it creates and
adds, and Postgres-only where it repeats the old startup's fixes."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import database
import migration_lock
import migrations
import pytest
from services.platform import readiness
from sqlalchemy import inspect, text
from sqlmodel import SQLModel, create_engine

HEAD = migrations.head_revision()


def _baseline_schema():
    """The schema as 0001 froze it: what an older backend's database holds,
    without the columns later migrations add."""
    import importlib.util

    path = migrations.BACKEND_DIR / "alembic" / "versions" / "0001_baseline.py"
    spec = importlib.util.spec_from_file_location("baseline_0001", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    schema, indexes = module._schema()
    import sqlalchemy as sa

    for name, table_name, columns, unique in indexes:
        table = schema.tables[table_name]
        sa.Index(name, *(table.c[c] for c in columns), unique=unique)
    return schema


@pytest.fixture
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "schema.sqlite"
    url = f"sqlite:///{path}"
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
    return create_engine(url)


def test_the_migrations_build_the_models_schema_from_nothing(db_file):
    assert migrations.current_revision(db_file) is None
    head = migrations.upgrade_to_head(db_file)
    assert head == HEAD and migrations.current_revision(db_file) == head
    tables = set(inspect(db_file).get_table_names())
    assert {t.name for t in SQLModel.metadata.sorted_tables} <= tables
    assert "alembic_version" in tables
    # What `alembic check` reports: nothing.
    assert migrations.schema_differences(db_file) == []


def test_a_database_from_the_old_startup_is_converged_not_rebuilt(db_file):
    # The old path: tables created from the models of the day, some columns
    # and some tables not yet known. Here: every table but two, and the
    # companies table without two later columns.
    skipped = {"architectures", "mcp_servers"}
    baseline = _baseline_schema()
    baseline.create_all(
        db_file,
        tables=[t for t in baseline.sorted_tables if t.name not in skipped],
    )
    with db_file.begin() as connection:
        connection.execute(text("ALTER TABLE companies DROP COLUMN git_base_branch"))
        connection.execute(text("ALTER TABLE companies DROP COLUMN git_workflow"))
        connection.execute(
            text(
                "INSERT INTO companies (company_name, autonomy_level, default_scope_size) VALUES ('Acme', 2, 'M')"
            )
        )
    migrations.upgrade_to_head(db_file)
    inspector = inspect(db_file)
    assert skipped <= set(inspector.get_table_names())
    companies = {c["name"] for c in inspector.get_columns("companies")}
    assert {"git_base_branch", "git_workflow"} <= companies
    with db_file.connect() as connection:
        row = connection.execute(
            text("SELECT company_name, git_workflow FROM companies")
        ).one()
    # The old startup's DEFAULT FALSE: the existing row gets false, not NULL.
    assert row[0] == "Acme" and row[1] in (0, False)
    # A column the model requires was added nullable (an existing row has no
    # value for it); that is the one difference left with the models, and it
    # is named, not hidden. git_base_branch is optional in the model too.
    differences = [
        (op[0], op[2], op[3])
        for group in migrations.schema_differences(db_file)
        for op in (group if isinstance(group, list) else [group])
    ]
    assert differences == [("modify_nullable", "companies", "git_workflow")]
    # Running it again changes nothing.
    migrations.upgrade_to_head(db_file)
    assert migrations.current_revision(db_file) == HEAD


def test_the_backend_refuses_a_database_that_is_not_at_head(db_file):
    with pytest.raises(
        migrations.SchemaBehindError, match=f"at unversioned and the code needs {HEAD}"
    ):
        migrations.require_schema_at_head(db_file)
    _baseline_schema().create_all(db_file)
    with db_file.begin() as connection:
        connection.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        )
        connection.execute(text("INSERT INTO alembic_version VALUES ('0000')"))
    with pytest.raises(
        migrations.SchemaBehindError, match=f"at 0000 and the code needs {HEAD}"
    ):
        migrations.require_schema_at_head(db_file)
    with db_file.begin() as connection:
        connection.execute(
            text("UPDATE alembic_version SET version_num = :v"), {"v": HEAD}
        )
    assert migrations.require_schema_at_head(db_file) == HEAD


def test_startup_runs_the_migrations_only_when_asked(db_file, monkeypatch):
    from config import settings

    monkeypatch.setattr(database, "engine", db_file)
    monkeypatch.setattr(settings, "DB_AUTO_UPGRADE", False)
    with pytest.raises(migrations.SchemaBehindError):
        database.prepare_database()
    monkeypatch.setattr(settings, "DB_AUTO_UPGRADE", True)
    database.prepare_database()
    assert migrations.current_revision(db_file) == HEAD
    monkeypatch.setattr(settings, "DB_AUTO_UPGRADE", False)
    database.prepare_database()  # at head now: nothing to do


def test_the_migration_scripts_have_one_head_and_the_ini_points_at_them():
    assert migrations.head_revision() == HEAD == "0084_github_binding_per_company"
    assert migrations.ALEMBIC_INI.is_file()
    assert (
        migrations.BACKEND_DIR / "alembic" / "versions" / "0001_baseline.py"
    ).is_file()


def test_the_baseline_is_frozen_a_later_model_change_does_not_leak_into_it(
    db_file, monkeypatch
):
    # A table and a column the models gain after 0001 must come from their
    # own migration, never from the baseline; otherwise that migration would
    # fail on a fresh database where 0001 had already created them.
    import sqlalchemy as sa

    extra = sa.Table(
        "later_table", SQLModel.metadata, sa.Column("id", sa.Integer, primary_key=True)
    )
    later_column = sa.Column("later_column", sa.String, nullable=True)
    SQLModel.metadata.tables["companies"].append_column(later_column)
    try:
        migrations.upgrade_to_head(db_file)
    finally:
        SQLModel.metadata.remove(extra)
        companies = SQLModel.metadata.tables["companies"]
        companies._columns.remove(later_column)
    inspector = inspect(db_file)
    assert "later_table" not in inspector.get_table_names()
    assert "later_column" not in {c["name"] for c in inspector.get_columns("companies")}
    source = (
        migrations.BACKEND_DIR / "alembic" / "versions" / "0001_baseline.py"
    ).read_text()
    imports = [
        line for line in source.splitlines() if line.startswith(("import ", "from "))
    ]
    assert not any("models" in line or "sqlmodel" in line for line in imports), imports


def test_a_legacy_sqlite_database_missing_a_foreign_key_column_converges(db_file):
    # sprints.specification_id references specifications: SQLite cannot add
    # that constraint in place, so the baseline adds it through a batch.
    import sqlalchemy as sa

    legacy = sa.MetaData()
    for table in _baseline_schema().sorted_tables:
        if table.name == "sprints":
            sa.Table(
                "sprints",
                legacy,
                *[c.copy() for c in table.columns if c.name != "specification_id"],
            )
        else:
            table.to_metadata(legacy)
    legacy.create_all(db_file)
    migrations.upgrade_to_head(db_file)
    inspector = inspect(db_file)
    assert "specification_id" in {c["name"] for c in inspector.get_columns("sprints")}
    assert any(
        fk["referred_table"] == "specifications"
        for fk in inspector.get_foreign_keys("sprints")
    )


def test_a_new_migration_can_be_generated_and_the_baseline_cannot_be_undone(
    db_file, tmp_path
):
    from alembic import command

    migrations.upgrade_to_head(db_file)
    config = migrations.alembic_config()
    versions = migrations.BACKEND_DIR / "alembic" / "versions"
    config.set_main_option("version_locations", f"{versions} {tmp_path}")
    script = command.revision(
        config, message="nothing yet", autogenerate=True, version_path=str(tmp_path)
    )
    generated = Path(script.path).read_text()
    assert "down_revision" in generated and f"'{HEAD}'" in generated
    with (
        pytest.raises(NotImplementedError, match="restore a backup"),
        db_file.begin() as connection,
    ):
        config.attributes["connection"] = connection
        command.downgrade(config, "base")


def test_tables_init_sql_made_get_the_baseline_indexes_they_lack(db_file):
    # A table that existed before 0001 (init.sql's) had only the indexes the
    # old startup added by hand; 0003 creates the rest of the baseline's.
    baseline = _baseline_schema()
    for table in baseline.sorted_tables:
        for index in list(table.indexes):
            table.indexes.discard(index)
    baseline.create_all(db_file)
    assert not inspect(db_file).get_indexes("specifications")
    migrations.upgrade_to_head(db_file)
    names = {i["name"] for i in inspect(db_file).get_indexes("specifications")}
    assert "ix_specifications_company_id" in names
    assert migrations.schema_differences(db_file) == []


# --- one migration at a time (app/migration_lock.py, issue #962) ----------------


class _Postgres:
    """A Postgres connection as the lock sees it: refuses the lock *busy* times."""

    class dialect:
        name = "postgresql"

    def __init__(self, busy=0, in_transaction=False):
        self.busy, self._in, self.log = busy, in_transaction, []

    def in_transaction(self):
        return self._in

    def execute(self, statement, _params):
        name = str(statement).split("SELECT ")[1].split("(")[0]
        self.log.append(name)
        if name.startswith("pg_try"):
            self.busy -= 1
        return self

    def scalar(self):
        return self.busy < 0

    def commit(self):
        self.log.append("commit")

    def invalidate(self):
        self.log.append("invalidate")


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(migration_lock.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(
        migration_lock.time, "sleep", lambda s: now.__setitem__(0, now[0] + s)
    )
    return now


def test_a_second_replica_waits_then_migrates_outside_a_transaction(clock):
    connection = _Postgres(busy=3)
    with migration_lock.held(connection):
        connection.log.append("migrate")
    assert clock[0] == 3 * migration_lock.POLL_SECONDS
    # Every try is committed: Alembic must open, and commit, its own transaction.
    assert connection.log == ["pg_try_advisory_lock", "commit"] * 3 + [
        "pg_try_advisory_lock",
        "commit",
        "migrate",
        "pg_advisory_unlock",
        "commit",
    ]


def test_inside_a_transaction_the_lock_lasts_until_its_commit(clock):
    connection = _Postgres(in_transaction=True)
    with migration_lock.held(connection):
        pass
    assert connection.log == ["pg_try_advisory_xact_lock"]


def test_the_wait_for_the_migration_lock_is_bounded_and_says_so(clock):
    with (
        pytest.raises(migration_lock.MigrationLockTimeout, match="nothing was changed"),
        migration_lock.held(_Postgres(busy=10**6), wait_seconds=20),
    ):
        pytest.fail("migrated without the lock")
    assert clock[0] == 20


def test_a_failed_migration_drops_the_connection_and_with_it_the_lock(clock):
    connection = _Postgres()
    with pytest.raises(ValueError), migration_lock.held(connection):
        raise ValueError
    assert connection.log[-1] == "invalidate"


# --- readiness (services/platform/readiness.py, issue #962) ---------------------


def _stamp(engine, version):
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32))")
        )
        connection.execute(text("DELETE FROM alembic_version"))
        connection.execute(
            text("INSERT INTO alembic_version VALUES (:v)"), {"v": version}
        )


def test_readiness_follows_the_schemas_version(db_file):
    assert readiness.probe(db_file)["reason"] == "schema_behind"  # no table yet
    for version, status, schema in (
        ("0001", "not_ready", "behind"),
        (HEAD, "ready", "at_head"),
        # A newer replica migrated: this one keeps serving through the rollout.
        ("9999_from_a_newer_release", "ready", "ahead"),
    ):
        _stamp(db_file, version)
        result = readiness.probe(db_file)
        assert (result["status"], result["schema"]) == (status, schema)
        assert version not in str(result)  # public: no version in the body


def test_an_unreachable_postgres_is_not_ready_and_its_error_stays_in_the_log():
    engine = create_engine("postgresql+psycopg2://someone@127.0.0.1:1/x")
    result = readiness.probe(engine)
    assert result == {
        "status": "not_ready",
        "postgres": "down",
        "schema": "unknown",
        "reason": "postgres_unreachable",
    }


@pytest.mark.asyncio
async def test_a_probe_that_hangs_is_bounded_and_not_started_twice():
    calls, release = [], threading.Event()

    def hang():
        calls.append(1)
        release.wait(5)
        return {"status": "ready"}

    ready = readiness.Readiness(hang, wait_seconds=0.05, reuse_seconds=60)
    try:
        answers = await asyncio.gather(ready.check(), ready.check())
        assert [a["reason"] for a in answers] == ["postgres_timeout"] * 2
        assert calls == [1]
    finally:
        release.set()
    for _ in range(100):
        if (await ready.check())["status"] == "ready":
            break
    assert (await ready.check())["status"] == "ready" and calls == [1]


@pytest.mark.asyncio
async def test_a_probe_that_fails_is_not_ready_and_is_tried_again():
    answers = iter([RuntimeError("boom"), {"status": "ready"}])

    def probe():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    ready = readiness.Readiness(probe)
    assert (await ready.check())["reason"] == "check_failed"
    assert (await ready.check())["status"] == "ready"


def test_the_routes_answer_with_their_status_code(test_client, monkeypatch):
    answer = {"status": "not_ready", "reason": "postgres_unreachable"}

    async def check():
        return answer

    monkeypatch.setattr(readiness, "check", check)
    response = test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["reason"] == "postgres_unreachable"
    # Liveness and the older route do not follow Postgres.
    assert test_client.get("/health/live").json() == {"status": "alive"}
    assert test_client.get("/health").status_code == 200
    answer = {"status": "ready"}
    response = test_client.get("/health/ready")
    assert response.status_code == 200
    # Without NATS the board and the sign-in still work: named, never a reason.
    monkeypatch.setattr(test_client.app.state, "nats_state", "connecting")
    response = test_client.get("/health/ready")
    assert response.status_code == 200 and response.json()["nats"] == "connecting"
