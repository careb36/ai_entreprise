"""What a module of ``services`` keeps between calls, held to the fixture.

``sqlite_session`` empties the database after every test, so the ids start
again, and a container a module keeps at its top level (by a task's, sprint's
or company's id, or any key a later test reuses) leaks from one test into the
next unless ``conftest.forget_process_state`` empties it. Every empty
container or cache a module of ``backend/app/services`` creates at its top
level is in ``conftest.PROCESS_STATE`` or in ``SAFE`` below, with the reason.
Also ``conftest.when_loaded``, by which a fixture acts on a module only once
the test has loaded it.

And where a request's queries run: a route or a dependency that takes a
database session is a ``def`` (``app/off_loop.py``, issue #1001).
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import conftest
from conftest import PROCESS_STATE, empty_process_state, when_loaded

APP = Path(__file__).resolve().parents[1] / "app"
CONTAINERS = {"dict", "list", "set", "OrderedDict", "defaultdict", "deque"}
CONTAINERS |= {"WeakKeyDictionary", "WeakValueDictionary", "WeakSet"}
CACHES = {"lru_cache", "cache"}

# What a module keeps that no later test can read as its own.
SAFE = {
    "services.contracts.tool_steps.ROLE_DENY": "a constant table of the code; tests change it only through monkeypatch",
    "services.evidence.protected_check.patterns_in_force": "the backend's own protected list and test map, shipped with the code",
    "services.platform.hooks._HANDLERS": "handlers installed once a process, by event name",
    "services.platform.readiness._bounded": "an engine for the engine it is given, holds no row",
    "services.platform.readiness._revisions": "a cache of the migration scripts shipped with the code",
    "services.platform.wstg_catalogue.catalogue": "a cache of a file shipped with the code",
    "services.platform.run_window_setting._calendar_files": "a cache of the holiday calendars shipped with the code",
    "services.platform.wstg_catalogue._by_short": "a cache of a file shipped with the code",
    "services.release.integration._SLOTS": "weak, by event loop: gone with the test's loop",
    "services.release.integration._LOCK_ENGINES": "an engine per database URL, holds no row",
    "services.management.owner_action_runner._TASKS": "a running owner action's task, removed by its own done callback",
    "services.management.owner_action_runner._LIVE": "the ids of running owner actions, removed by the job when it ends",
    "services.management.owner_git_runner._TASKS": "a running owner action's task, removed by its own done callback",
    "services.loop.branch_overlap._TASKS": "a running branch overlap check, removed by its own done callback",
    "services.release.audit_tag._RUNNING": "a running git tag anchor, removed by its own done callback",
    "services.tools.code_graph._SYNCS": "a running background sync, removed by its own thread when it ends; a test that starts one waits for it (wait_for_persists)",
}


def _name(node: ast.AST) -> str:
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Attribute):
        return target.attr
    return getattr(target, "id", "")


def _kept(tree: ast.Module) -> list[str]:
    """The names a module's top level binds to an empty container or a cache."""
    found = []
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            value = node.value
            empty_literal = isinstance(value, (ast.Dict, ast.List, ast.Set)) and not (
                getattr(value, "keys", None) or getattr(value, "elts", None)
            )
            empty_call = (
                isinstance(value, ast.Call)
                and _name(value) in CONTAINERS
                and not (_name(value) in {"dict", "list", "set"} and value.args)
            )
            if empty_literal or empty_call:
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                found += [t.id for t in targets if isinstance(t, ast.Name)]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_name(d) in CACHES for d in node.decorator_list):
                found.append(node.name)
    return found


def _services_state() -> set[str]:
    out = set()
    for path in sorted((APP / "services").rglob("*.py")):
        module = ".".join(path.relative_to(APP).with_suffix("").parts)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        out |= {f"{module.removesuffix('.__init__')}.{name}" for name in _kept(tree)}
    return out


def test_every_module_level_container_of_services_is_cleared_or_safe():
    unknown = sorted(_services_state() - set(PROCESS_STATE) - set(SAFE))
    assert not unknown, (
        "Add each to conftest.PROCESS_STATE (emptied after every test) or, "
        f"if no later test can read it as its own, to SAFE with why: {unknown}"
    )


def test_every_listed_container_exists():
    for dotted in [*PROCESS_STATE, *SAFE]:
        name, attr = dotted.rsplit(".", 1)
        assert hasattr(importlib.import_module(name), attr), dotted
    assert not set(PROCESS_STATE) & set(SAFE)


def test_the_fixture_empties_what_a_loaded_module_keeps():
    from services.platform import locks

    locks._local_held.add(1)
    empty_process_state()
    assert locks._local_held == set()


def test_when_loaded_acts_now_or_right_after_a_later_import(tmp_path, monkeypatch):
    (tmp_path / "process_state_probe.py").write_text("VALUE = 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "process_state_probe", raising=False)
    seen = []

    when_loaded("process_state_probe", lambda module: seen.append(module.VALUE))
    assert seen == []
    import process_state_probe

    assert seen == [1]
    when_loaded("process_state_probe", lambda module: seen.append(2))
    assert seen == [1, 2]
    del sys.modules[process_state_probe.__name__]


def test_hooks_loaded_while_integration_jobs_is_still_importing(monkeypatch):
    # A test whose first import is integration_jobs loads hooks from inside
    # it: the after-import action then finds the jobs module in sys.modules
    # without install() yet, and must register the stand-in, not call it.
    import types

    calls = []

    class Hooks:
        SPRINT_CLOSED = "sprint.closed"

        def on(self, event, handler):
            calls.append(("on", handler))

        def off(self, event, handler):
            calls.append(("off", handler))

    half = types.ModuleType("services.release.integration_jobs")
    monkeypatch.setitem(sys.modules, "services.release.integration_jobs", half)
    conftest._listen_for_closed_sprints(Hooks())
    assert calls == [("on", conftest._integrate_after_close)]


# --- a request's queries run on a thread, never on the event loop ------------

ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
ROUTE_METHODS |= {"api_route", "websocket"}
OPENS_A_SESSION = {"Session", "get_session"}


def _handles_requests(function: ast.AST) -> bool:
    """A route, or a dependency: something with ``Depends`` in its signature."""
    return any(_name(d) in ROUTE_METHODS for d in function.decorator_list) or any(
        isinstance(n, ast.Call) and _name(n) == "Depends"
        for n in ast.walk(function.args)
    )


def _reaches_the_database(function: ast.AST) -> list[int]:
    """The lines where *function* names a session, or connects the engine."""
    return [
        node.lineno
        for node in ast.walk(function)
        if (isinstance(node, ast.Name) and node.id in OPENS_A_SESSION)
        or (isinstance(node, ast.Attribute) and node.attr in OPENS_A_SESSION)
        or (
            isinstance(node, ast.Attribute)
            and node.attr in {"connect", "begin"}
            and _name(node.value) == "engine"
        )
        or (isinstance(node, ast.arg) and node.arg == "session")
    ]


def _on_the_loop(source: str, router: bool) -> list[str]:
    """The ``async def``s of a module that take or open a session. In a router
    every one counts, a helper too; elsewhere the routes and the dependencies."""
    return [
        f"{node.name}:{line}"
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.AsyncFunctionDef)
        and (router or _handles_requests(node))
        for line in _reaches_the_database(node)[:1]
    ]


# ``database.get_session`` opens the session on the loop, and no connection.
def test_no_route_or_dependency_queries_the_database_on_the_event_loop():
    """There is no list of exceptions, so none can grow. What a handler calls,
    and an attribute read again after a commit, are held while the suite runs
    (``_preconditions.requests_query_off_the_loop``)."""
    found = [
        f"{path.relative_to(APP)}:{each}"
        for path in sorted(APP.rglob("*.py"))
        for each in _on_the_loop(
            path.read_text(encoding="utf-8"), path.parent.name == "routers"
        )
    ]
    assert not found, (
        "An async def with a database session runs its queries on the event loop, "
        "where one that waits stops /health/live. Make it a def and send what it "
        f"awaits to the loop with off_loop.on_loop: {found}"
    )


def test_the_check_sees_a_route_a_dependency_and_a_helper():
    route = """
@router.get("/x")
async def x(session: Session = Depends(get_session)):
    return session.get(Company, 1)
"""
    dependency = """
async def caller(request: Request, db=Depends(get_session)):
    return db.get(User, 1)
"""
    helper = """
async def _load(nats, session):
    return session.get(Company, 1)
"""
    own_session = """
@router.get("/x")
async def x():
    with Session(engine) as opened:
        return opened.get(Company, 1)
"""
    for source in (route, own_session):
        assert _on_the_loop(source, router=True)
        assert _on_the_loop(source, router=False)
    assert _on_the_loop(dependency, router=False)
    assert _on_the_loop(helper, router=True)
    assert not _on_the_loop(route.replace("async def", "def"), router=True)
