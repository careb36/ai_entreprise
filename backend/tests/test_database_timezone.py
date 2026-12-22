"""database.py: the Postgres session is pinned to UTC.

The models write aware datetimes into ``timestamp`` columns and board
comments carry naive UTC text; only a UTC session keeps the two comparable.
"""

import database


def test_postgres_connections_ask_for_a_utc_session():
    args = database._connect_args("postgresql+psycopg2://u:p@h:5432/db")
    assert args["options"] == "-c timezone=utc"


def test_a_postgres_whose_host_vanished_is_not_waited_for_for_ever():
    args = database._connect_args("postgresql+psycopg2://u:p@h:5432/db")
    assert args["connect_timeout"] == 10  # seconds
    assert args["tcp_user_timeout"] == 60_000  # milliseconds
    probes = args["keepalives_interval"] * args["keepalives_count"]
    assert args["keepalives_idle"] + probes == 60


def test_other_engines_get_no_options():
    assert database._connect_args("sqlite://") == {}


def test_the_backend_engine_is_postgres_so_the_pin_applies():
    assert database.engine.url.drivername == "postgresql+psycopg2"
