"""Two requests with one ``Idempotency-Key`` at once, on a real Postgres.

Called by ``test_replicas.py`` when ``REPLICAS_POSTGRES_URL`` is set. Each
request is the route's own code in a thread and a session of its own, as two
replicas would run it: on a loop's worker thread, as FastAPI calls it.
"""

import asyncio
import secrets
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi import HTTPException
from models import Company, Sprint
from routers.company_export import CompanyImportRequest, import_company
from routers.enterprise import init_company
from routers.sprint import start_sprint
from schemas import CompanyInitRequest, SprintStartRequest
from services.management import company_export
from services.platform import idempotency, locks
from sqlmodel import Session, func, select
from starlette.concurrency import run_in_threadpool

REQUESTS = 4


def _outcomes(engine, race, send):
    def one():
        with Session(engine) as session:
            try:
                return asyncio.run(send(session))
            except HTTPException as exc:
                return exc.status_code, exc.detail["code"]

    return race(*[one] * REQUESTS)


def _hold(outcomes, results):
    """One request did the work; the others got its result or a 409."""
    refused = [o for o in outcomes if isinstance(o, tuple)]
    assert all(o == (409, idempotency.IN_PROGRESS) for o in refused), outcomes
    answered = [o for o in outcomes if isinstance(o, dict)]
    assert answered and all(o == answered[0] for o in answered), outcomes
    assert results == 1


def _import(engine, race):
    name = f"Import {secrets.token_hex(4)}"
    routine = {"title": "Daily", "assignee": "Developer"}
    routine["schedule"] = {"every": "day", "at": "09:00", "timezone": "UTC"}
    file = {
        "manifest": {"format": company_export.FORMAT},
        "content": {
            "company": {"company_name": name},
            "agents": [{"role": "Developer"}],
            "routines": [routine],
        },
    }
    req, key = CompanyImportRequest(file=file), secrets.token_hex(8)
    made = _outcomes(
        engine,
        race,
        lambda s: run_in_threadpool(import_company, req, s, None, key),
    )
    with Session(engine) as session:
        ids = session.exec(select(Company.id).where(Company.company_name == name)).all()
    _hold(made, len(ids))


def _every_route(engine, race):
    _import(engine, race)
    name = f"Race {secrets.token_hex(4)}"
    company = CompanyInitRequest(company_name=name, agents=[{"role": "PO"}])
    app = SimpleNamespace(state=SimpleNamespace(nats_client=None))
    request = SimpleNamespace(app=app)
    key = secrets.token_hex(8)
    created = _outcomes(
        engine,
        race,
        lambda session: run_in_threadpool(
            init_company, company, request, session, None, key
        ),
    )
    with Session(engine) as session:
        ids = session.exec(select(Company.id).where(Company.company_name == name)).all()
    _hold(created, len(ids))

    sprint = SprintStartRequest(
        company_id=ids[0],
        sprint_name=name,
        start_date="2026-01-01",
        scope_size="S",
        urgent=True,
        backlog_items=[{"title": "One"}],
    )
    started = _outcomes(
        engine,
        race,
        lambda session: run_in_threadpool(start_sprint, sprint, session, None, key),
    )
    with Session(engine) as session:
        count = session.exec(
            select(func.count(Sprint.id)).where(Sprint.sprint_name == name)
        ).one()
    _hold(started, count)
    # Once they are over, a repeat gets the same result.
    with Session(engine) as session:
        again = start_sprint(sprint, session, None, key)
    assert again in started


def check(engine, race, monkeypatch):
    _every_route(engine, race)

    @contextmanager
    def no_lock(session, name, ident=0):
        yield True

    # The unique constraint alone holds: the lock only spares the work.
    monkeypatch.setattr(locks, "held_by_transaction", no_lock)
    _every_route(engine, race)
