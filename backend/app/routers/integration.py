"""A sprint's integration: its task branches merged, the suite run, one request (issue #314).

``GET /v1/sprints/{id}/integration`` (Viewer) is the plan (which branches,
in which order) beside the latest integration and the earlier ones, and the
state of the latest one's reviews (``review``: the latest review, whether it
is approved and whether the company requires that before a merge;
``routers/integration_reviews.py``). Each earlier one carries its DevOps
conflict resolutions (``details["resolutions"]``) and the checks on its
merged tree (``integration_checks.summary``: the suite, type check and lint).
``POST /v1/sprints/{id}/integrate`` (Manager) integrates now; the task worker
does it on its own when a sprint closes (``services/release/integration.py``).
``POST /v1/sprints/{id}/integration/publish`` (Manager) pushes the
integration branch and opens one pull or merge request for the sprint
(``services/release/integration_publish.py``).
``POST /v1/sprints/{id}/integration/{integration_id}/resolutions/{n}/accept``
(Manager, not the sprint's requester) accepts a DevOps resolution the daemon
held for a person, as written or edited by the person first (``edit``), then
integrates again (``services/release/resolution_accept.py``,
``resolution_edit.py``, issue #781).
``GET /v1/companies/{id}/integration/conflict_metrics`` (Viewer) is the
company's merge-conflict metrics, measured from its recorded integrations
(``services/release/conflict_metrics.py``, issue #781).
"""

from collections.abc import Callable
from typing import Any

from auth_policy import current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from models import Sprint, User
from models.integration import SprintIntegration
from off_loop import on_loop
from pydantic import Field
from schemas import RequestModel
from services.contracts import lock_files, refusals
from services.loop import sod_requesters
from services.platform import sod
from services.release import (
    conflict_metrics,
    integration,
    integration_checks,
    integration_review,
    resolution_accept,
    resolution_edit,
)
from services.release.git_publish import PublishRefused
from services.release.integration_publish import publish_spec, record_publication
from services.release.local_merge import (
    integration_merge_spec,
    needs_diff,
    record_integration_merge,
)
from services.workspace.workspace_daemon import (
    DAEMON_UNAVAILABLE_DETAIL,
    DaemonError,
    DaemonUnavailable,
    daemon_request,
)
from sqlmodel import Session, select

from routers.sod import EmergencyAsked

router = APIRouter(prefix="/v1", tags=["Integration"])

# A push and the platform's CLI run on the person's machine; give them time.
PUBLISH_TIMEOUT_SECONDS = 150.0
HISTORY_LIMIT = 20


class EditedRegions(RequestModel):
    path: str = Field(min_length=1, max_length=500)
    regions: list[str] = Field(max_length=40)


class NamedDrop(RequestModel):
    path: str = Field(min_length=1, max_length=500)
    side: str = Field(pattern="^(ours|theirs)$")
    line: str = Field(min_length=1, max_length=resolution_edit.MAX_DROP_LINE)
    reason: str = Field(min_length=1, max_length=resolution_edit.MAX_DROP_REASON)


class ResolutionEdit(RequestModel):
    """A person's edit of the held proposal: each region's text, and the lines it drops."""

    files: list[EditedRegions] = Field(min_length=1, max_length=50)
    drops: list[NamedDrop] = Field(default_factory=list)


class AcceptAsked(EmergencyAsked):
    """Accept a held resolution, as written or with the person's ``edit``."""

    edit: ResolutionEdit | None = None


def _sprint(session: Session, user: User | None, sprint_id: int, role: str) -> Sprint:
    sprint = session.get(Sprint, sprint_id)
    if sprint is None:
        raise HTTPException(status_code=404, detail=refusals.say("sprint_not_found"))
    require_company_role(session, user, sprint.company_id, role)
    return sprint


def _who(user: User | None) -> str:
    return (user.full_name or user.email) if user is not None else "A person"


@router.get("/sprints/{sprint_id}/integration")
def sprint_integration(
    sprint_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """The plan, the latest integration and the earlier ones, newest first."""
    sprint = _sprint(session, user, sprint_id, "Viewer")
    history = session.exec(
        select(SprintIntegration)
        .where(
            SprintIntegration.sprint_id == sprint.id,
            SprintIntegration.company_id == sprint.company_id,
        )
        .order_by(SprintIntegration.created_at.desc(), SprintIntegration.id.desc())
        .limit(HISTORY_LIMIT)
    ).all()
    return {
        **integration.plan(session, sprint.id),
        "latest": history[0] if history else None,
        "review": integration_review.state(
            session, sprint.company_id, history[0] if history else None
        ),
        "history": [
            {
                "id": row.id,
                "status": row.status,
                "trigger": row.trigger,
                "commit": row.commit,
                "created_at": row.created_at,
                # DevOps's attempts at this integration's conflict (#781):
                # the resolver's answer is a claim, ``observed`` the daemon's.
                "resolutions": (row.details or {}).get("resolutions") or [],
                # Each lock file in conflict: regenerated, or why not (#1014).
                "lock_files": lock_files.of_integration(row.details),
                # The suite, type check and lint on its merged tree, observed.
                "checks": integration_checks.summary(row.test_run),
                "checks_note": integration_checks.note(row.test_run),
            }
            for row in history
        ],
    }


@router.get("/companies/{company_id}/integration/conflict_metrics")
def company_conflict_metrics(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Conflicts per sprint, the share resolved without a person, and how agent resolutions fared."""
    require_company_role(session, user, company_id, "Viewer")
    return conflict_metrics.for_company(session, company_id)


def _refused(exc: Exception) -> HTTPException:
    if isinstance(
        exc,
        (
            integration.IntegrationRefused,
            PublishRefused,
            integration_review.IntegrationReviewRefused,
        ),
    ):
        # A forge_disabled refusal answers with its code (issue #727).
        return HTTPException(
            status_code=exc.status, detail=getattr(exc, "body", exc.detail)
        )
    if isinstance(exc, DaemonUnavailable):
        return HTTPException(status_code=503, detail=DAEMON_UNAVAILABLE_DETAIL)
    return HTTPException(status_code=exc.status, detail=exc.message)


@router.post("/sprints/{sprint_id}/integrate", status_code=201)
def integrate_sprint(
    sprint_id: int,
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Merge the sprint's done task branches now and run the suite on the result."""
    sprint = _sprint(session, user, sprint_id, "Manager")
    try:
        return on_loop(
            integration.integrate,
            getattr(request.app.state, "nats_client", None),
            session.get_bind(),
            sprint.id,
            trigger="manual",
            requested_by=f"human:{_who(user)}",
        )
    except (integration.IntegrationRefused, DaemonUnavailable, DaemonError) as exc:
        raise _refused(exc) from exc


@router.post("/sprints/{sprint_id}/integration/publish", status_code=201)
def publish_sprint_integration(
    sprint_id: int,
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Push the latest integration branch and open the sprint's pull or merge request."""
    sprint = _sprint(session, user, sprint_id, "Manager")
    row = integration.latest(session, sprint.id)
    if row is None or row.company_id != sprint.company_id:
        raise HTTPException(
            status_code=409, detail=refusals.say("sprint_not_integrated")
        )
    try:
        reply = on_loop(
            daemon_request,
            getattr(request.app.state, "nats_client", None),
            "workspace.git.publish",
            publish_spec(session, row),
            timeout=PUBLISH_TIMEOUT_SECONDS,
        )
        return record_publication(session, row, reply, published_by=_who(user))
    except (PublishRefused, DaemonUnavailable, DaemonError) as exc:
        session.rollback()
        raise _refused(exc) from exc


@router.post("/sprints/{sprint_id}/integration/merge", status_code=201)
def merge_sprint_integration(
    sprint_id: int,
    request: Request,
    payload: EmergencyAsked | None = None,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Merge the latest integration branch into the base branch, locally: nothing is pushed.

    A release: the person who started the sprint does not merge it
    (segregation of duties, ``services/platform/sod.py``), unless the body's
    ``emergency_reason`` lets it through as an emergency change (issue #831).
    """
    sprint = _sprint(session, user, sprint_id, "Manager")
    row = integration.latest(session, sprint.id)
    if row is None or row.company_id != sprint.company_id:
        raise HTTPException(
            status_code=409, detail=refusals.say("sprint_not_integrated")
        )
    actor = sod.actor_of(session, user)
    try:
        sod.enforce(
            session,
            sprint.company_id,
            sod.RELEASE,
            {"kind": "sprint_integration", "id": row.id, "sprint_id": sprint.id},
            actor,
            sod_requesters.of_sprint(session, sprint),
            emergency_reason=payload.emergency_reason if payload else None,
        )
    except sod.SodRefused as refused:
        raise HTTPException(
            status_code=refused.status, detail=refused.detail
        ) from refused
    nats_client = getattr(request.app.state, "nats_client", None)
    try:
        # A company that hosts the factory: its protected paths are matched
        # against the daemon's diff of the integration (``protected_merge``).
        diff = (
            on_loop(integration_review.read_diff, nats_client, session, row)
            if needs_diff(session, row)
            else None
        )
        reply = on_loop(
            daemon_request,
            nats_client,
            "workspace.git.merge",
            integration_merge_spec(session, row, diff, merger=user),
            timeout=PUBLISH_TIMEOUT_SECONDS,
        )
        return record_integration_merge(
            session,
            row,
            reply,
            merged_by=_who(user),
            merged_by_user_id=actor.user_id if actor else None,
        )
    except (
        PublishRefused,
        integration_review.IntegrationReviewRefused,
        DaemonUnavailable,
        DaemonError,
    ) as exc:
        session.rollback()
        raise _refused(exc) from exc


@router.post(
    "/sprints/{sprint_id}/integration/{integration_id}/resolutions/{index}/accept",
    status_code=201,
)
def accept_conflict_resolution(
    sprint_id: int,
    integration_id: int,
    index: int,
    request: Request,
    payload: AcceptAsked | None = None,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    """Accept the lines a held DevOps resolution drops, and integrate again.

    The daemon checks the proposal again and commits it only when it drops
    exactly the lines shown. With ``edit`` the person's own region texts are
    sent instead, a claim the daemon checks from the start and commits only
    when it drops exactly the lines the edit names. The person who started
    the sprint does not accept it (segregation of duties, ``sod.ACCEPT_HELD``),
    unless the body's ``emergency_reason`` lets it through as an emergency
    change (issue #831).
    """
    sprint = _sprint(session, user, sprint_id, "Manager")
    nats_client = getattr(request.app.state, "nats_client", None)

    def accept() -> dict:
        try:
            row, note = resolution_accept.target(session, sprint, integration_id, index)
            edited = _edited(note, payload.edit if payload else None)
            actor = sod.actor_of(session, user)
            outcome = resolution_accept.segregate(
                session,
                sprint,
                row,
                index,
                actor,
                payload.emergency_reason if payload else None,
            )
            return resolution_accept.accept(
                nats_client,
                session,
                row,
                index,
                by=_who(user),
                by_user_id=actor.user_id if actor else None,
                sod_outcome=outcome,
                edited=edited,
            )
        except resolution_accept.AcceptRefused as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
        except (DaemonUnavailable, DaemonError) as exc:
            session.rollback()
            raise _refused(exc) from exc

    return on_loop(
        _accept_and_integrate,
        nats_client,
        session.get_bind(),
        sprint.id,
        accept,
        requested_by=f"human:{_who(user)}",
    )


async def _accept_and_integrate(
    nats_client: Any,
    engine: Any,
    sprint_id: int,
    accept: Callable[[], dict],
    requested_by: str,
) -> dict:
    """*accept*, on a thread, and the integration that follows, under the
    sprint's lock, which belongs to the event loop."""
    async with integration.sprint_lock(engine, sprint_id) as owned:
        if not owned:
            raise HTTPException(
                status_code=409, detail=refusals.say("integration_running")
            )
        entry = await run_in_threadpool(accept)
        if entry["status"] != "committed":
            return {"accepted": entry, "integration": None}
        # The suite, the type check and the lint judge the result, as after DevOps's own commit.
        try:
            after = await integration.attempt(
                nats_client,
                engine,
                sprint_id,
                trigger="manual",
                requested_by=requested_by,
            )
        except (integration.IntegrationRefused, DaemonUnavailable, DaemonError) as exc:
            reason = getattr(exc, "detail", None) or getattr(exc, "message", str(exc))
            return {"accepted": entry, "integration": None, "integration_error": reason}
    return {"accepted": entry, "integration": {"id": after.id, "status": after.status}}


def _edited(note: dict, edit: ResolutionEdit | None) -> list[dict] | None:
    """The person's edit as the daemon's files, or ``None``; 422 when it does not fit the proposal."""
    if edit is None:
        return None
    try:
        return resolution_edit.edited_files(
            note,
            [f.model_dump() for f in edit.files],
            [d.model_dump() for d in edit.drops],
        )
    except resolution_edit.EditRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
