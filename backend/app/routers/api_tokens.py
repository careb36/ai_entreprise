"""API tokens for external callers."""

import session_cookies
from auth_policy import ROLE_RANK, current_user_if_required, require_company_role
from database import get_session
from fastapi import APIRouter, Depends, HTTPException, Request
from models import User
from pydantic import Field
from schemas import STRICT, RequestModel
from services.contracts import refusals
from services.platform import api_tokens, teams
from sqlmodel import Session

router = APIRouter(prefix="/v1/auth/tokens", tags=["Company"])


class CreateTokenRequest(RequestModel):
    model_config = STRICT

    company_id: int
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=list)
    role: str = Field(default=api_tokens.DEFAULT_ROLE, pattern="^(Viewer|Manager)$")
    # None: never expires; otherwise 1 to 365 days.
    expires_in_days: int | None = Field(
        default=api_tokens.DEFAULT_DAYS, ge=1, le=api_tokens.MAX_DAYS
    )


def _serialize(t) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "scopes": t.scopes,
        "role": t.role,
        "created_by": t.created_by,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "expires_at": t.expires_at.isoformat() if t.expires_at else None,
        "expired": api_tokens.expired(t),
        "revoked_at": t.revoked_at.isoformat() if t.revoked_at else None,
        "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
    }


def _own_role(session: Session, user: User | None, company_id: int) -> str | None:
    """The caller's effective role (teams included): a token never outranks it."""
    if user is None:
        return None
    return teams.member_role(session, company_id, user.id)


SSO_SESSION_MESSAGE = (
    "Your company requires single sign-on: sign in with SSO to create an API "
    "token. A token is never stronger than the sign-in that made it."
)


@router.post("")
def create_api_token(
    req: CreateTokenRequest,
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, req.company_id, "Manager")
    # A token never mints tokens: a leaked one cannot outlive its own revocation.
    if getattr(user, "_api_token_company_id", None) is not None:
        raise HTTPException(status_code=403, detail=refusals.say("token_creates_token"))
    own = _own_role(session, user, req.company_id)
    if own is not None and ROLE_RANK[req.role] > ROLE_RANK.get(own, 0):
        raise HTTPException(
            status_code=403,
            detail=refusals.say("token_role_too_high", own=own, role=req.role),
        )
    # Under a requirement of SSO, only a session that signed in through SSO
    # mints a token (docs/archive/design/SSO.md, decision 1). The method is
    # the server-side session family's, never the caller's word.
    # An owner action acts for a person but carries no sign-in of its own.
    family = (
        None
        if getattr(user, "_owner_action_run_id", None) is not None
        else session_cookies.family_of_request(session, request)
    )
    mine = family is not None and family.user_id == getattr(user, "id", None)
    method = family.method if mine else None
    reason = api_tokens.sso_refusal(session, req.company_id, method)
    if reason is not None:
        api_tokens.audit_create_refused(
            session,
            req.company_id,
            getattr(user, "email", None),
            getattr(user, "id", None),
            method,
            reason,
        )
        raise HTTPException(
            status_code=403, detail={"code": reason, "message": SSO_SESSION_MESSAGE}
        )
    token, raw = api_tokens.create_token(
        session,
        req.company_id,
        req.name,
        getattr(user, "email", None),
        req.scopes,
        role=req.role,
        expires_in_days=req.expires_in_days,
        # The cap on every use reads the id (issue #512); a token never mints
        # tokens (refused above), so this is a person's account id.
        created_by_user_id=getattr(user, "id", None),
        sign_in_method=method,
    )
    return {**_serialize(token), "token": raw}


@router.get("")
def list_api_tokens(
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Viewer")
    rows = api_tokens.list_tokens(session, company_id)
    return {"tokens": [_serialize(t) for t in rows]}


@router.post("/{token_id}/revoke")
def revoke_api_token(
    token_id: int,
    company_id: int,
    session: Session = Depends(get_session),  # noqa: B008
    user: User | None = Depends(current_user_if_required),  # noqa: B008
):
    require_company_role(session, user, company_id, "Manager")
    ok = api_tokens.revoke(session, token_id, company_id)
    if not ok:
        raise HTTPException(status_code=404, detail=refusals.say("token_not_found"))
    return {"revoked": True}
