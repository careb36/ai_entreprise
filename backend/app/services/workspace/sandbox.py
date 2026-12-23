"""Where agent-written code runs: the sandbox the backend asks the daemon for.

The delivery test run (``delivery_checks.run_delivery_tests``) and the
Developer's own test runs (``developer_tools``) execute code a model wrote.
Both send ``request_for(company)`` with their ``workspace.execute`` request;
the daemon (``vscode-daemon/sandbox.py``) runs the command that way and
replies with what it applied, which ``record_test_run`` keeps on the run's
evidence and ``check_sandbox`` reports. The applied sandbox is an observation
of the daemon; the backend's request is not evidence of anything.

``host`` is a finding a Manager sees, never a refutation: the tests still ran
and their exit status still decides.
"""

from __future__ import annotations

from typing import Any

from config import settings
from nats_client import NATSClient
from off_loop import on_loop

from services.contracts import refusals
from services.contracts.sandbox_report import check_sandbox  # noqa: F401 - re-exported

MODES = ("host", "container", "bwrap")


class PolicyUnavailable(RuntimeError):
    """The company's sandbox could not be read. Agent code is then not run at
    all: the deployment's default (often ``host``) must never stand in for a
    company that asked for isolation."""


def mode_for(company: Any) -> str:
    """The company's mode, else the deployment's; ``container`` when the
    setting names none (issue #766: never the host by accident)."""
    own = str(getattr(company, "delivery_sandbox", None) or "").strip().lower()
    if own in MODES:
        return own
    default = str(settings.DELIVERY_SANDBOX or "container").strip().lower()
    return default if default in MODES else "container"


def request_for(company: Any) -> dict[str, Any]:
    """The ``sandbox`` field of a ``workspace.execute`` request for agent code."""
    names = getattr(company, "sandbox_env", None) or []
    return {
        "mode": mode_for(company),
        # No image: the project's own, built by the daemon from its stacks
        # (``stack_image``, issue #766); a configured one wins, as before.
        "image": (settings.DELIVERY_SANDBOX_IMAGE or "").strip() or None,
        "stack_image": not (settings.DELIVERY_SANDBOX_IMAGE or "").strip(),
        "network": settings.DELIVERY_SANDBOX_NETWORK,
        "cpus": settings.DELIVERY_SANDBOX_CPUS,
        "memory_mb": settings.DELIVERY_SANDBOX_MEMORY_MB,
        "pids_limit": settings.DELIVERY_SANDBOX_PIDS,
        "env": [str(n) for n in names if isinstance(n, str) and n.strip()],
        # Container mode: the project's dependency cache volume (the daemon's
        # ``sandbox_cache.py``); its report comes back as ``sandbox.cache``.
        "cache": bool(settings.DELIVERY_SANDBOX_CACHE),
        # Container mode: the environment volume of the project for this
        # company (``sandbox_cache.prepare_env``), reported as
        # ``sandbox.environment``; the scope keeps companies apart.
        "environment": bool(settings.DELIVERY_SANDBOX_ENV),
        "scope": scope_for(getattr(company, "id", None)),
    }


# The daemon's own ceiling for one command (``vscode-daemon/shell_exec.py``).
DAEMON_MAX_SECONDS = 900
REPLY_MARGIN_SECONDS = 30.0


def test_seconds() -> int:
    """How long the daemon lets one test run go on (issue #766)."""
    try:
        seconds = int(settings.DELIVERY_TEST_RUN_SECONDS)
    except (TypeError, ValueError):
        seconds = 600
    return min(max(seconds, 1), DAEMON_MAX_SECONDS)


def test_wait() -> float:
    """How long the backend waits for a test run's answer."""
    return max(
        float(settings.DELIVERY_TEST_TIMEOUT_SECONDS),
        test_seconds() + REPLY_MARGIN_SECONDS,
    )


def lock_files_request(box: dict[str, Any]) -> dict[str, Any]:
    """The ``lock_files`` field of a merge request (issue #1014): the company's
    sandbox *box*, in which a conflicted lock file is regenerated, with the network a dependency
    install has, and only while installs are on."""
    network = settings.DELIVERY_INSTALL_ENABLED and settings.DELIVERY_INSTALL_NETWORK
    return {
        "sandbox": {**box, "network": bool(network)},
        "timeout_seconds": lock_files_wait(),
    }


def lock_files_wait() -> float:
    """What a merge that may regenerate a lock file adds to the backend's wait."""
    return min(float(settings.DELIVERY_INSTALL_TIMEOUT_SECONDS), DAEMON_MAX_SECONDS)


def scope_for(company_id: Any) -> str:
    """What keeps one company's environment volume apart from another's on
    the same folder; empty for the deployment's default."""
    return f"company:{company_id}" if isinstance(company_id, int) else ""


def request_for_company_id(
    company_id: int | None, engine: Any = None
) -> dict[str, Any]:
    """``request_for`` with the company read from *engine* (the deployment's
    default when there is no company). Raises ``PolicyUnavailable`` when the
    company cannot be read."""
    company = None
    if company_id is not None:
        try:
            from database import engine as default_engine
            from models.company import Company
            from sqlmodel import Session

            with Session(engine or default_engine) as session:
                company = session.get(Company, company_id)
        except Exception as e:  # Fail closed, with the reason.
            raise PolicyUnavailable(
                f"the company's sandbox could not be read ({type(e).__name__})"
            ) from e
    return request_for(company)


def request_for_sprint(
    sprint: dict[str, Any] | None, engine: Any = None
) -> dict[str, Any]:
    """``request_for`` for the company of *sprint* (its ``company_id``, else
    the sprint row's). Raises ``PolicyUnavailable`` when it cannot be read."""
    sprint = sprint or {}
    company_id = sprint.get("company_id")
    if company_id is None and sprint.get("id") is not None:
        try:
            from database import engine as default_engine
            from models.sprint import Sprint
            from sqlmodel import Session

            with Session(engine or default_engine) as session:
                row = session.get(Sprint, sprint["id"])
                company_id = row.company_id if row is not None else None
        except Exception as e:  # Fail closed, with the reason.
            raise PolicyUnavailable(
                f"the sprint's company could not be read ({type(e).__name__})"
            ) from e
    return request_for_company_id(company_id, engine)


CACHE_RESET_ACTION = "sandbox_cache_reset"
# The daemon's volume inspect and removal, each bounded at 60 s there.
CACHE_RESET_TIMEOUT_SECONDS = 150.0


class CacheResetRefused(RuntimeError):
    """The reset could not be asked for; ``status`` is the HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def project_path(session: Any, company_id: int) -> str | None:
    """The company's project folder as recorded at discovery, latest first."""
    from models.company import ProjectDiscovery
    from sqlmodel import select

    discovery = session.exec(
        select(ProjectDiscovery)
        .where(ProjectDiscovery.company_id == company_id)
        .order_by(ProjectDiscovery.created_at.desc(), ProjectDiscovery.id.desc())
    ).first()
    return discovery.project_path if discovery and discovery.project_path else None


def reset_cache(
    nats_client: NATSClient | None, session: Any, company_id: int, actor: str
) -> dict[str, Any]:
    """A person's reset of the project's dependency cache volume, through the
    daemon (``workspace.sandbox.reset``): the daemon removes only its own
    volume (name and label) and, once it is gone, clears the failed installs
    and the quarantine. Its answer is audited and returned as it came."""
    from services.platform.agent_service import AgentService
    from services.workspace.workspace_daemon import DaemonError, daemon_request

    path = project_path(session, company_id)
    if not path:
        raise CacheResetRefused(409, refusals.say("project_folder_unset"))
    try:
        reply = on_loop(
            daemon_request,
            nats_client,
            "workspace.sandbox.reset",
            {"workspace_root": path, "scope": scope_for(company_id)},
            CACHE_RESET_TIMEOUT_SECONDS,
        )
    except DaemonError as e:
        raise CacheResetRefused(e.status, e.message) from e
    volume = reply.get("volume_reset")
    if not isinstance(volume, dict):
        raise CacheResetRefused(502, refusals.say("daemon_unreadable"))
    environment = reply.get("environment_reset")
    result = {
        "volume": reply.get("volume"),
        "volume_reset": volume,
        "quarantine_cleared": bool(reply.get("quarantine_cleared")),
        "quarantined": reply.get("quarantined"),
        "failed_installs_before": reply.get("failed_installs_before"),
        "environment_reset": environment if isinstance(environment, dict) else None,
    }
    if isinstance(environment, dict) and all(
        isinstance(v, dict) and (v.get("removed") or v.get("absent"))
        for v in environment.get("volumes") or []
    ):
        # The environments are gone: what the container installs left is
        # gone with them, so the next delivery installs again.
        result["install_records_cleared"] = _forget_container_installs(
            session, company_id
        )
    audit = AgentService().audit_interaction(
        session=session,
        company_id=company_id,
        interaction_id=f"company:{company_id}:sandbox-cache",
        agent_id=f"human:{actor}",
        action=CACHE_RESET_ACTION,
        details={"company_id": str(company_id), "path": path},
        result=result,
        decision_signature=None,
        cost_tokens=0,
    )
    session.commit()
    return {"company_id": company_id, "path": path, **result, "audit_log_id": audit.id}


def _forget_container_installs(session: Any, company_id: int) -> list[str]:
    """Drop the company's install records for container mode
    (``dependency_install.install_key``: ``container:<root>``); the keys
    dropped."""
    from models.company import Company

    company = session.get(Company, company_id)
    installs = dict(getattr(company, "dependency_installs", None) or {})
    dropped = sorted(k for k in installs if str(k).startswith("container:"))
    if dropped:
        company.dependency_installs = {
            k: v for k, v in installs.items() if k not in dropped
        }
        session.add(company)
    return dropped


def valid_env_name(name: str) -> bool:
    """An environment variable name: letters, digits and underscores."""
    return bool(name) and name.replace("_", "").isalnum() and not name[0].isdigit()
