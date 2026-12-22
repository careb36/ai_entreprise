"""Who may create a company on this instance (issue #952).

A company's Owner chooses the folder its agents work in, on the computer of
whoever runs the daemon, so creating one is more than having an account:

- with ``REGISTRATION_MODE=open``, any signed-in person may, as the mode says;
- with ``invite`` or ``closed``, an Owner of a company on this instance, or
  the instance's first account (whoever installed it). A person invited as
  Viewer or Manager works in the company that invited them and creates none;
- without ``AUTH_REQUIRED`` there are no people to tell apart: allowed.

``may_read_folders`` is the same rule for the routes that show the daemon's
folders outside a company (the folder picker, the project check and the scan
of the New company form), and also admits a Manager, who chooses the folder
of their own company.

Named after NIST SP 800-53 AC-6 (least privilege).
"""

from __future__ import annotations

from models import CompanyMember, User
from sqlalchemy import func
from sqlmodel import Session, select

from services.platform import registration, teams

REFUSED = (
    "On this instance a company is created by an Owner of one, or by the "
    "instance's first account"
)
FOLDERS_REFUSED = (
    "Reading folders on the daemon's computer needs a Manager of a company, "
    "or the instance's first account"
)


def is_first_account(session: Session, user: User) -> bool:
    return user.id == session.exec(select(func.min(User.id))).one()


def _token_role(user: User) -> str | None:
    """The role of an API token's caller; ``None`` for a person."""
    if getattr(user, "_api_token_company_id", None) is None:
        return None
    return getattr(user, "_api_token_role", None) or "Manager"


def may_create(session: Session, user: User | None) -> bool:
    if user is None or registration.mode() == registration.OPEN:
        return True
    if _token_role(user) is not None:
        return False  # a company needs a person as its Owner
    owner = session.exec(
        select(CompanyMember.id)
        .where(CompanyMember.user_id == user.id, CompanyMember.human_role == "Owner")
        .limit(1)
    ).first()
    return owner is not None or is_first_account(session, user)


def may_read_folders(session: Session, user: User | None) -> bool:
    if user is None or may_create(session, user):
        return True
    manager = teams.ROLE_RANK["Manager"]
    token_role = _token_role(user)
    if token_role is not None:
        return teams.ROLE_RANK.get(token_role, 0) >= manager
    companies = session.exec(
        select(CompanyMember.company_id).where(CompanyMember.user_id == user.id)
    ).all()
    return any(
        teams.ROLE_RANK.get(teams.member_role(session, company_id, user.id) or "", 0)
        >= manager
        for company_id in companies
    )
