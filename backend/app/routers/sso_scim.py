"""
SCIM settings router — an Owner issues, rotates and revokes a connection's SCIM token (issue #717).

Endpoints (a signed-in Owner only; API tokens are refused, as for the rest
of the SSO settings):
- ``GET    /v1/companies/{id}/sso/scim``       — the base URL the provider is
  given and the live token's dates (never its value).
- ``POST   /v1/companies/{id}/sso/scim/token`` — issue a token, revoking the
  live one (rotation); the value is in this answer only.
- ``DELETE /v1/companies/{id}/sso/scim/token`` — revoke it: SCIM stops at once.

While the company requires SSO, a token is issued only from a session that
signed in through SSO, as API tokens are (``docs/archive/design/SSO.md``,
decision 1): a token is never stronger than the sign-in that made it.
Design and threat model: ``docs/design/scim.md``.
"""

import session_cookies
from auth_policy import current_user_if_required
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from models import SsoConnection, User
from services.platform import api_tokens, scim_tokens
from sqlmodel import Session, select

from routers.sso_admin import _owner

router = APIRouter(prefix="/v1", tags=["SSO"])

SSO_SESSION_MESSAGE = (
    "This company requires single sign-on: sign in through it to issue a SCIM token."
)


def _connection(session: Session, company_id: int) -> SsoConnection:
    row = session.exec(
        select(SsoConnection).where(SsoConnection.company_id == company_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="no SSO connection")
    return row


def _base_url(request: Request, conn: SsoConnection) -> str:
    return str(request.base_url).rstrip("/") + f"/v1/scim/v2/{conn.id}"


@router.get("/companies/{company_id}/sso/scim")
async def get_scim(
    company_id: int,
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    _owner(session, user, company_id)
    conn = _connection(session, company_id)
    return {
        "base_url": _base_url(request, conn),
        "token": scim_tokens.serialize(scim_tokens.live(session, conn.id)),
    }


@router.post("/companies/{company_id}/sso/scim/token")
async def issue_scim_token(
    company_id: int,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    actor = _owner(session, user, company_id)
    conn = _connection(session, company_id)
    family = session_cookies.family_of_request(session, request)
    method = (
        family.method if family is not None and family.user_id == actor.id else None
    )
    reason = api_tokens.sso_refusal(session, company_id, method)
    if reason is not None:
        scim_tokens.audit_issue_refused(session, conn, actor.email, method, reason)
        raise HTTPException(
            status_code=403, detail={"code": reason, "message": SSO_SESSION_MESSAGE}
        )
    token, raw = scim_tokens.issue(session, conn, actor.email, actor.id)
    response.headers["Cache-Control"] = "no-store"
    return {
        "base_url": _base_url(request, conn),
        "token": scim_tokens.serialize(token),
        "value": raw,
    }


@router.delete("/companies/{company_id}/sso/scim/token", status_code=204)
async def revoke_scim_token(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
    user: User | None = Depends(current_user_if_required),  # noqa: B008 - FastAPI dependency marker.
):
    actor = _owner(session, user, company_id)
    conn = _connection(session, company_id)
    if not scim_tokens.revoke(session, conn, actor.email):
        raise HTTPException(status_code=404, detail="no SCIM token")
