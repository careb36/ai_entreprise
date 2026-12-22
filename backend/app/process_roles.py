"""Which work a backend process does (docs/design/worker-process-role.md, issue #1001).

``BACKEND_ROLES`` names the roles, separated by commas:

- ``api``: the HTTP API, the live stream and what a request starts.
- ``workers``: the background loops (the task worker, the outbox, the agents'
  cycles, the schedules), on a thread and event loop of their own
  (``worker_runtime``).

The default is both, in one process. A role is a process type of the
Twelve-Factor App (factors VI and VIII): the same image and settings, started
as ``app.main:app`` (the API, with the workers unless told otherwise) or as
``app.worker:app`` (the workers alone).
"""

API = "api"
WORKERS = "workers"
ALL = frozenset({API, WORKERS})


class RolesError(ValueError):
    """``BACKEND_ROLES`` cannot be served by the entry point that was started."""


def parse(value: str) -> frozenset[str]:
    """The roles *value* names; empty means every role, an unknown one is refused."""
    names = frozenset(part.strip().lower() for part in value.split(",") if part.strip())
    unknown = names - ALL
    if unknown:
        raise RolesError(
            f"BACKEND_ROLES names {', '.join(sorted(unknown))}; "
            f"the roles are {', '.join(sorted(ALL))}"
        )
    return names or ALL


def of_api_process(value: str) -> frozenset[str]:
    """The roles of ``app.main:app``; refused when *value* leaves the API out."""
    roles = parse(value)
    if API not in roles:
        raise RolesError(
            "BACKEND_ROLES leaves the API out: start app.worker:app for the workers alone"
        )
    return roles


def of_worker_process(value: str) -> frozenset[str]:
    """The role of ``app.worker:app``; refused when *value* leaves the workers out."""
    if WORKERS not in parse(value):
        raise RolesError("BACKEND_ROLES leaves the workers out: start app.main:app")
    return frozenset({WORKERS})
