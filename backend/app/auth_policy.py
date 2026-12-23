"""Opt-in authentication and company membership policy."""

from auth_deps import bearer_of, get_current_user, has_credentials
from config import settings
from database import get_session
from fastapi import Depends, HTTPException, Request
from models import CompanyMember, SsoConnection, SsoDomain, SsoIdentity, User
from services.contracts import refusals
from services.contracts.emails import normalize_email
from services.platform import company_creation, teams
from services.platform.teams import ROLE_RANK
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlmodel import Session, select


def current_user_if_required(
    request: Request,
    session: Session = Depends(get_session),  # noqa: B008 - FastAPI dependency marker.
) -> User | None:
    if not settings.AUTH_REQUIRED:
        # Even when auth is not required, resolve the user from the token or
        # the session cookie if one is sent, so ownership and memberships work.
        try:
            if has_credentials(request):
                return get_current_user(
                    request=request, credentials=bearer_of(request), session=session
                )
        except (OperationalError, PoolTimeout):
            raise  # The database did not answer: the request's queries would not either.
        except Exception:  # noqa: BLE001, S110 - Optional identity is ignored when auth is disabled.
            pass
        return None
    return get_current_user(
        request=request, credentials=bearer_of(request), session=session
    )


def require_company_role(
    session: Session, user: User | None, company_id: int, minimum: str
) -> None:
    if user is None:
        return
    # API token callers carry their company and role on the synthetic user.
    token_company = getattr(user, "_api_token_company_id", None)
    if token_company is not None:
        if token_company != company_id:
            raise HTTPException(status_code=403, detail=refusals.say("not_a_member"))
        token_role = getattr(user, "_api_token_role", "Manager")
        if ROLE_RANK.get(token_role, 0) < ROLE_RANK[minimum]:
            raise HTTPException(
                status_code=403, detail=refusals.say("role_required", role=minimum)
            )
        return
    # The effective role: the member's own role raised by their teams' roles
    # (Viewer or Manager, never Owner); a team never makes anyone a member.
    role = teams.member_role(session, company_id, user.id)
    if role is None:
        raise HTTPException(status_code=403, detail=refusals.say("not_a_member"))
    if ROLE_RANK.get(role, 0) < ROLE_RANK[minimum]:
        raise HTTPException(
            status_code=403, detail=refusals.say("role_required", role=minimum)
        )


def require_authenticated(user: User | None) -> None:
    if settings.AUTH_REQUIRED and user is None:
        raise HTTPException(
            status_code=401,
            detail=refusals.say("not_authenticated"),
            headers={"WWW-Authenticate": "Bearer"},
        )


def require_company_creation(session: Session, user: User | None) -> None:
    """Refuse a caller who may not create a company here (``company_creation``)."""
    require_authenticated(user)
    if not company_creation.may_create(session, user):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "company_creation_refused",
                "message": company_creation.REFUSED,
            },
        )


def require_folder_access(session: Session, user: User | None) -> None:
    """Refuse a caller who may not see the daemon's folders outside a company."""
    require_authenticated(user)
    if not company_creation.may_read_folders(session, user):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "folders_refused",
                "message": company_creation.FOLDERS_REFUSED,
            },
        )


def viewer_company_ids(session: Session, user: User) -> list[int]:
    token_company = getattr(user, "_api_token_company_id", None)
    if token_company is not None:
        return [token_company]
    return list(
        session.exec(
            select(CompanyMember.company_id).where(
                CompanyMember.user_id == user.id,
                CompanyMember.human_role.in_(ROLE_RANK),
            )
        ).all()
    )


def _listed(emails: str) -> set[str]:
    """The accounts a comma-separated setting names."""
    return {normalize_email(e) for e in emails.split(",") if e.strip()}


def is_support_admin(user: User | None) -> bool:
    """Whether *user* is listed in ``SUPPORT_ADMIN_EMAILS``.

    With authentication disabled and no token, every caller acts as an admin,
    as on the other routes of a local demo.
    """
    if user is None:
        return not settings.AUTH_REQUIRED
    return normalize_email(user.email or "") in _listed(settings.SUPPORT_ADMIN_EMAILS)


def require_support_admin(user: User | None) -> None:
    require_authenticated(user)
    if not is_support_admin(user):
        raise HTTPException(
            status_code=403, detail=refusals.say("support_admin_required")
        )


OPERATOR_REFUSALS = {
    "operator_not_configured": "No operator is configured: set OPERATOR_EMAILS.",
    "not_operator": "Requires an operator of this deployment (OPERATOR_EMAILS).",
    "operator_sso_required": (
        "The operator's email domain signs in with SSO: link this account to the provider."
    ),
}


def operator_refusal(session: Session, user: User | None) -> str | None:
    """Why *user* is not an operator of the deployment, or ``None`` when they are.

    An operator is an account listed in ``OPERATOR_EMAILS``; an empty list means
    nobody is, also without ``AUTH_REQUIRED``. Registration does not verify an
    email, so where a provider can vouch for the address (its domain is
    verified by DNS for a company whose SSO connection is enabled) the account
    must hold an identity that provider gave for that same address.
    """
    operators = _listed(settings.OPERATOR_EMAILS)
    if not operators:
        return "operator_not_configured"
    email = normalize_email(user.email or "") if user is not None else ""
    if user is None or email not in operators:
        return "not_operator"
    issuers = session.exec(
        select(SsoConnection.issuer)
        .join(SsoDomain, SsoDomain.company_id == SsoConnection.company_id)
        .where(
            SsoConnection.enabled == True,
            SsoDomain.domain == email.rsplit("@", 1)[-1],
            SsoDomain.status == "verified",
        )
    ).all()
    if not issuers:
        return None
    vouched = session.exec(
        select(SsoIdentity.email).where(
            SsoIdentity.user_id == user.id, SsoIdentity.issuer.in_(issuers)
        )
    ).all()
    if email in {normalize_email(e or "") for e in vouched}:
        return None
    return "operator_sso_required"


def require_operator(session: Session, user: User | None) -> None:
    """403 with a named ``code`` unless *user* is an operator of the deployment."""
    refusal = operator_refusal(session, user)
    if refusal is not None:
        raise HTTPException(
            status_code=403,
            detail={"code": refusal, "message": OPERATOR_REFUSALS[refusal]},
        )
