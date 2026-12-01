"""
Directory sync router — a connection's Microsoft Graph or Google Directory
group sync, configured by the company's Owners (issue #716).

Endpoints (a signed-in Owner only; API tokens are refused, as for the rest of
the SSO settings):
- ``GET    /v1/companies/{id}/sso/directory-sync``               — the
  configuration (never the secret), the state with its named reason, the last
  runs and the least-privileged setup the provider needs.
- ``PUT    /v1/companies/{id}/sso/directory-sync``               — store or
  change it; an omitted secret keeps the stored one.
- ``DELETE /v1/companies/{id}/sso/directory-sync``               — remove it
  and its secret; memberships stay as last applied.
- ``POST   /v1/companies/{id}/sso/directory-sync/release-guard`` — let the
  next run apply the removals the guard held.

The sync itself runs in the background, never on a request or a sign-in.
Design and threat model: ``docs/design/sso-group-sync.md``.
"""

from auth_policy import current_user_if_required
from database import get_session
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from models import SsoConnection, User
from pydantic import Field
from schemas import RequestModel
from services.platform import sso_directory
from sqlmodel import Session, select

from routers.sso_admin import _owner

router = APIRouter(prefix="/v1", tags=["SSO"])

NO_STORE = {"Cache-Control": "no-store"}


class DirectorySyncIn(RequestModel):
    enabled: bool = False
    client_id: str | None = Field(default=None, max_length=256)
    secret: str | None = Field(default=None, max_length=sso_directory.MAX_SECRET_CHARS)
    key_id: str | None = Field(default=None, max_length=128)
    subject: str | None = Field(default=None, max_length=320)


def _connection(session: Session, company_id: int) -> SsoConnection:
    row = session.exec(
        select(SsoConnection).where(SsoConnection.company_id == company_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="no SSO connection")
    return row


def _answer(session: Session, conn: SsoConnection, **extra) -> JSONResponse:
    session.refresh(conn)
    return JSONResponse(
        {**sso_directory.view(session, conn), **extra}, headers=NO_STORE
    )


@router.get("/companies/{company_id}/sso/directory-sync")
async def get_directory_sync(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    _owner(session, user, company_id)
    return _answer(session, _connection(session, company_id))


@router.put("/companies/{company_id}/sso/directory-sync")
async def put_directory_sync(
    company_id: int,
    body: DirectorySyncIn,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    actor = _owner(session, user, company_id)
    conn = _connection(session, company_id)
    try:
        changed = sso_directory.save(
            session,
            conn,
            actor,
            enabled_=body.enabled,
            client_id=body.client_id,
            secret=body.secret,
            key_id=body.key_id,
            subject=body.subject,
        )
    except sso_directory.DirectoryConfigError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    return _answer(session, conn, changed=changed)


@router.delete("/companies/{company_id}/sso/directory-sync", status_code=204)
async def delete_directory_sync(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    actor = _owner(session, user, company_id)
    conn = _connection(session, company_id)
    if not sso_directory.delete(session, conn, actor):
        raise HTTPException(status_code=404, detail="no Directory sync")


@router.post("/companies/{company_id}/sso/directory-sync/release-guard")
async def release_directory_guard(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    actor = _owner(session, user, company_id)
    conn = _connection(session, company_id)
    try:
        sso_directory.release_guard(session, conn, actor)
    except sso_directory.DirectoryConfigError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    return _answer(session, conn)
