"""Fixtures ``conftest.py`` imports, kept here for its size."""

import pytest
import shared_sqlite

__all__ = [
    "acknowledgements_out_of_the_way",
    "delivery_tests_off_for_the_suite",
    "requests_query_off_the_loop",
]


@pytest.fixture(autouse=True)
def acknowledgements_out_of_the_way(request, monkeypatch):
    """The suite runs with tests off and the host sandbox (the defaults), which
    need an Owner's acknowledgement before a sprint starts (issue #766). Tests
    about something else start sprints as before; a test marked
    ``preconditions`` gets the real check (``test_sprint_start_preconditions.py``)."""
    if request.node.get_closest_marker("preconditions"):
        return
    from services.loop import preconditions

    monkeypatch.setattr(preconditions, "unmet", lambda session, company_id: [])
    # Nor do they name a project folder for the company (issue #966).
    monkeypatch.setattr(preconditions, "folder_missing", lambda session, cid: False)


@pytest.fixture(autouse=True)
def delivery_tests_off_for_the_suite(monkeypatch):
    """``DELIVERY_TESTS_ENABLED`` is on by default (issue #766). Tests about
    something else deliver against a fake daemon that runs no tests, as
    before; a test about the test run turns it on itself, after this."""
    from config import settings

    monkeypatch.setattr(settings, "DELIVERY_TESTS_ENABLED", False)


@pytest.fixture(autouse=True)
def requests_query_off_the_loop():
    """No request of the test queried the database on the event loop, however
    deep the call or lazy the attribute: a query that waits there stops
    ``/health/live`` too (``app/off_loop.py``, issue #1001)."""
    shared_sqlite.ON_THE_LOOP.clear()
    yield
    seen = list(shared_sqlite.ON_THE_LOOP)
    assert not seen, f"queries on the API's event loop: {seen[:3]}"
