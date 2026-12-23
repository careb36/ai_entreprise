"""Enterprise router — multi-tenancy governance, quota management, and analytics.

Endpoints:
- ``POST /v1/init_company``        — bootstrap a new company with its agents.
- ``POST /v1/approve_task``        — retired approval endpoint (410 Gone).
- ``GET  /v1/enterprise/quotas``   — token usage per business unit.
- ``GET  /v1/analytics/summary``   — AI Scrum Master sprint health report.
- ``POST /v1/discover_team``       — auto-detect project stack and suggest an AI team.
- ``GET  /v1/enterprise/lineage``  — time-travel debugging: architectural decisions for a file.
- ``GET  /v1/capabilities``        — public report of which optional backend features are enabled.

The analytics endpoints are in ``routers/enterprise_analytics.py`` and the
agent management in ``routers/enterprise_agents.py``, registered beside this
router in ``main.py``; their names are re-exported here.
"""

import asyncio
from pathlib import Path

from auth_policy import (
    current_user_if_required,
    require_authenticated,
    require_company_creation,
    require_company_role,
    require_folder_access,
    viewer_company_ids,
)
from config import settings
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Request
from logging_config import logger
from models import BusinessUnit, Company, User
from off_loop import on_loop
from schemas import (
    CompanyInitRequest,
    DiscoveryRequest,
)
from services.contracts import refusals
from services.loop import foundation_setup
from services.loop.company_service import CompanyService
from services.planning.discovery_service import DiscoveryService
from services.platform import forge_policy_setting, memory_graph, registration
from services.platform.idempotency import Attempt, IdempotencyRefused
from services.release import git_setup, project_folder
from services.workspace import sandbox
from services.workspace.workspace_daemon import (
    DAEMON_UNAVAILABLE_DETAIL,
    DaemonError,
    DaemonUnavailable,
    inspect_project,
    materialized_snapshot,
    without_snapshot,
)
from sqlmodel import Session

from routers import company_sync, idempotent
from routers.enterprise_agents import (  # noqa: F401 - re-exported
    _ROLE_RESPONSIBILITIES,
    _agent_company,
    _build_template_prompt,
    create_agent,
    delete_agent,
    generate_agent_prompt,
    list_agents,
    update_agent,
)
from routers.enterprise_analytics import (  # noqa: F401 - re-exported
    _ANCHOR_COMMIT,
    _ANCHOR_DATE,
    get_orchestration_health,
    get_project_health,
    quota_usage_history,
)
from routers.request_limits import request_limits

router = APIRouter(prefix="/v1", tags=["Enterprise"])

NO_PERMISSIONS = (
    "No access level is enforced or recorded. The autonomy level, the risk "
    "tier and the forge policy decide what waits for a person."
)


@router.post("/init_company", tags=["Core"])
def init_company(
    req: CompanyInitRequest,
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
    idempotency_key: idempotent.IdempotencyKeyHeader = None,
):
    """Bootstrap a new company (CompanyService); its Git workflow and its foundation sprint follow the folder, as the daemon observed it (``services/release/git_setup.py``, ``services/loop/foundation_setup.py``). With an ``Idempotency-Key``, once (``routers/idempotent.py``)."""
    require_company_creation(session, user)
    with idempotent.once(session, user, "init_company", idempotency_key, req) as once:
        return once.replay or _create_company(req, request, session, user, once)


def _create_company(
    req: CompanyInitRequest,
    request: Request,
    session: Session,
    user: User | None,
    once: Attempt,
) -> dict:
    base = git_setup.clean_base(req.git_base_branch)
    nats = getattr(request.app.state, "nats_client", None)
    # The Owner's forge policy, checked against the ceiling before anything
    # is created; with "Bring my local copy up to date", the local base is
    # fast-forwarded first, so what follows reads the current files (#745).
    synced = on_loop(company_sync.before_creation, nats, req, base)
    # One inspection of the folder serves both observations — the Git
    # workflow (a repository or not) and the foundation sprint (a repository
    # with code or not). Both are the daemon's; the request's own word only
    # asks for the sprint or declines it.
    observed = on_loop(foundation_setup.observe_folder, nats, req.project_path)
    foundation = foundation_setup.decide(observed, req.foundation_sprint)
    # The wizard's Scan read the folder before the fast-forward: the stack is
    # read again from this inspection, so it matches what the agents read.
    stack = on_loop(
        company_sync.stack_after_sync, synced, observed["project"], req.detected_stack
    )
    service = CompanyService(session)
    try:
        result = service.init_company(
            company_name=req.company_name,
            agents=req.agents,
            default_scope_size=req.default_scope_size,
            autonomy_level=req.autonomy_level,
            project_path=req.project_path,
            detected_stack=stack,
            owner_user_id=user.id if user is not None else None,
            start_now=req.start_now,
            git_workflow=git_setup.workflow_for(
                git_setup.is_repository(
                    observed["project"], (req.project_path or "").strip()
                ),
                req.git_workflow,
            ),
            git_base_branch=base,
            doc_language=req.doc_language,
            plan_foundation=foundation["planned"],
            commit=False,
        )
        # The decision and its reason, with the daemon's observation beside
        # it (services/loop/foundation_setup.py).
        result["foundation_sprint"] = foundation
        if any(level != "none" for level in (req.permissions or {}).values()):
            result["skipped"] = [{"field": "permissions", "reason": NO_PERMISSIONS}]
        if stack is not req.detected_stack:
            result["detected_stack"] = stack  # read again after the sync
        # The Owner's choice and what the daemon observed, on the new company's
        # record, and the key's stored result: one transaction with the company.
        result = company_sync.after_creation(session, user, result, req, synced)
        once.keep(result, result["company_id"])
        service.finish_company(result["company_id"], req.company_name)
        return result
    except IdempotencyRefused:
        raise  # Another request stored this key first: 409, nothing created.
    except Exception as exc:  # noqa: BLE001 - Translate service failures to a sanitized API error.
        logger.error(f"Company initialization failed: {exc}")
        if synced is not None:
            # Fast-forwarded with no company to record it on: say so in the log.
            logger.warning(f"init_company: the local base sync was {synced}")
        raise HTTPException(
            status_code=500, detail="Internal server error during initialization"
        )


@router.post("/approve_task", tags=["Enterprise"])
def approve_task():
    raise HTTPException(
        status_code=410,
        detail="POST /v1/approve_task was removed; use POST /v1/agent_runs/{id}/approve (issue #42)",
    )


@router.get("/enterprise/quotas", tags=["Enterprise"])
def get_quotas(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Return token usage and limits for all business units of a company."""
    require_company_role(session, user, company_id, "Viewer")
    service = CompanyService(session)
    return service.get_quotas(company_id)


@router.post("/enterprise/quotas/{bu_id}/reset", tags=["Enterprise"])
def reset_quota(
    bu_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Reset a business unit's token usage to zero, at the start of a billing cycle."""
    if user is not None:
        unit = session.get(BusinessUnit, bu_id)
        if not unit:
            raise HTTPException(
                status_code=404,
                detail=refusals.say("business_unit_not_found", unit=bu_id),
            )
        require_company_role(session, user, unit.company_id, "Manager")
    service = CompanyService(session)
    try:
        return service.reset_quota(bu_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/capabilities", tags=["Enterprise"])
def get_capabilities(
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
) -> dict[str, bool | int | str | dict[str, int] | None]:
    """
    Report which optional backend features are available.

    Public like ``/health``: it exposes configuration flags, never company
    data, so the frontend can hide navigation for disabled features.
    """
    return {
        "agent_graph": bool(settings.AGENT_GRAPH_ENABLED),
        # Memory search on pgvector, and the knowledge graph apart (issue #328).
        "memory": getattr(request.app.state, "memory_client", None) is not None,
        "memory_graph": bool(getattr(request.app.state, "memory_graph", False))
        and memory_graph.graph_enabled(),
        "github": bool(settings.GITHUB_TOKEN),
        "auth_required": bool(settings.AUTH_REQUIRED),
        "support_agent": bool(settings.SUPPORT_AGENT_ENABLED),
        # Where GitHub can reach this backend; null when not configured.
        "public_api_url": (settings.PUBLIC_API_URL or "").rstrip("/") or None,
        # The widest forge policy a company may choose here (FORGE_POLICY_MAX):
        # the New company form offers nothing above it (issue #745).
        "forge_policy_max": forge_policy_setting.ceiling(),
        # What the sign-in pages say about new accounts (issue #952): the
        # mode, whether someone may register now without an invitation, and
        # the password rule.
        "registration_mode": registration.mode(),
        "registration_open": registration.open_to_anyone(session),
        "password_min_length": int(settings.PASSWORD_MIN_LENGTH),
        # How long the browser waits for each long request, in seconds.
        "request_limits": request_limits(),
    }


@router.get("/models", tags=["Enterprise"])
async def list_models(request: Request):
    """
    Return the live LLM model catalogue from the proxy.

    Proxies the ``/v1/models`` response from the internal LLM proxy so that
    the frontend can build a dynamic model selector without hardcoding model
    names or tiers.  The proxy refreshes each configured provider's
    catalogue (DeepSeek by default; Gemini, Qwen and Nebius when their keys
    are set) every hour and classifies models by capability tier.

    Response shape::

        {
          "models": [
            {"id": "deepseek-v4-pro", "provider": "deepseek", "tier": "strategic", "description": "..."},
            ...
          ],
          "orchestrator": "deepseek-flash",
          "refreshed_at": 1712345678.0
        }
    """
    llm_client = getattr(request.app.state, "llm_client", None)
    if llm_client is None:
        raise HTTPException(
            status_code=503, detail=refusals.say("model_proxy_unavailable")
        )
    try:
        data = await asyncio.to_thread(llm_client.get_available_models)
        if not data:
            raise HTTPException(
                status_code=502, detail=refusals.say("model_catalogue_empty")
            )
        return data
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - Translate upstream catalogue failures to an API error.
        logger.error("Failed to fetch model catalogue: %s", exc)
        raise HTTPException(
            status_code=502, detail=refusals.say("model_proxy_unreachable")
        )


def _local(path: str) -> str:
    return str(Path(path).expanduser().resolve())


@router.post("/discover_team", tags=["Enterprise"])
def discover_team(
    req: DiscoveryRequest,
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """
    Scan a project path to detect its technology stack and suggest an AI team.

    Phase 1 (deterministic): filesystem walk + config-file parsing.
    Phase 2 (AI): LLM proxy reasons about the stack and suggests a team with
    per-role justifications. Falls back to rule-based team if LLM unavailable.

    If ``company_id`` is provided, the result is persisted in the
    ``project_discovery`` table, and it becomes the folder that company's
    agents write to, so that needs a Manager of the company.
    """
    if req.company_id is not None:
        require_authenticated(user)
        require_company_role(session, user, req.company_id, "Manager")
    else:
        require_folder_access(session, user)
    llm_proxy_url = None
    llm_client = getattr(request.app.state, "llm_client", None)
    if llm_client:
        llm_proxy_url = llm_client.base_url
    service = DiscoveryService(session, llm_proxy_url=llm_proxy_url)

    # The project is on the user's machine: the workspace daemon there checks
    # the folder and sends a snapshot of its files, which is scanned here.
    project = None
    daemon_missing = False
    try:
        project = on_loop(
            inspect_project,
            getattr(request.app.state, "nats_client", None),
            req.project_path,
            snapshot=True,
        )
    except DaemonUnavailable:
        daemon_missing = True
    except DaemonError as exc:
        raise HTTPException(
            status_code=422 if exc.status in {400, 404} else exc.status,
            detail=exc.message,
        )

    if project is not None and not project.get("is_dir"):
        host = (project.get("host") or {}).get("hostname") or "the workspace machine"
        raise HTTPException(
            status_code=422,
            detail=refusals.say(
                "folder_not_found", host=host, path=project.get("path")
            ),
        )

    before = None
    if req.company_id is not None:
        # The folder changes under the same rules as in Settings (issue #966).
        before = sandbox.project_path(session, req.company_id)
        found = project["path"] if project is not None else _local(req.project_path)
        try:
            project_folder.guard(session, req.company_id, found)
        except project_folder.FolderRefused as exc:
            raise HTTPException(status_code=409, detail=exc.detail) from exc

    def _scan_snapshot():
        with materialized_snapshot(project.get("snapshot") or {}) as mirror:
            return service.discover_project_team(
                company_id=req.company_id,
                project_path=mirror,
                stored_path=project["path"],
                project_name=project.get("name"),
            )

    try:
        if project is not None:
            discovery, detected_stack, suggested_team = _scan_snapshot()
            project_path = project["path"]
        else:
            # No daemon: a folder this server can see (e.g. a Linux host
            # mounted at the same path) is scanned directly.
            discovery, detected_stack, suggested_team = service.discover_project_team(
                company_id=req.company_id,
                project_path=req.project_path,
            )
            project_path = _local(req.project_path)
    except ValueError as exc:
        if daemon_missing:
            raise HTTPException(status_code=503, detail=DAEMON_UNAVAILABLE_DETAIL)
        raise HTTPException(status_code=422, detail=str(exc))
    if req.company_id is not None:  # the folder it writes to: its workflow follows it
        company = session.get(Company, req.company_id)
        if company is not None and before != project_path:
            project_folder.settle(
                session,
                company,
                before,
                project,
                project_path,
                **company_sync._actor(session, user),
            )
            session.commit()
        else:
            git_setup.record(session, req.company_id, project, project_path)
    return {
        "discovery_id": discovery.id if discovery else None,
        "detected_stack": detected_stack,
        "suggested_team": suggested_team,
        "project_path": project_path,
        "project": without_snapshot(project) if project is not None else None,
    }


@router.get("/enterprise/lineage", tags=["Enterprise"])
def get_code_lineage(
    file_path: str,
    company_id: int | None = None,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """
    Time-Travel Debugging: retrieve all architectural decisions that modified a file.

    Queries the Neo4j Temporal Knowledge Graph for ``Episodic`` nodes connected
    to a ``Semantic`` node whose ``id`` ends with *file_path* via a
    ``MODIFIED_BY`` relationship.  Returns up to 10 most recent decisions.
    Without the graph (``NEO4J_ENABLED=false``) the answer is ``recorded:
    false`` with the reason (``services/memory_graph.lineage``).
    """
    require_authenticated(user)
    if company_id is not None:
        require_company_role(session, user, company_id, "Viewer")
    company_ids = viewer_company_ids(session, user) if user is not None else []
    return memory_graph.lineage(
        file_path, company_id, company_ids, scoped=user is not None
    )
