"""Who may create an account on this instance (``REGISTRATION_MODE``, issue #952).

The operator chooses the mode; the register route enforces it here:

- ``open``: anyone who reaches the instance may register.
- ``invite`` (the default): the first account of an empty instance registers
  freely (whoever installs it), and every later one with the token of a
  pending invitation addressed to its email.
- ``closed``: the register route creates no account, not even the first.

Single sign-on and SCIM are not registrations: they create an account only in
a company whose Owner turned them on, for a domain that company proved by DNS
(``sso_flow.resolve_identity``, ``scim_users``), and never as an Owner. They
work in every mode, and are the only way in under ``closed``.

A refusal depends on the mode, on whether the instance has any account and on
the token, never on whether the address has an account, so the route keeps
answering alike for a known and an unknown one (issue #541, WSTG-v42-IDNT-04).

The first account is decided under a transaction lock (``locks.REGISTRATION``)
held to the commit of the insert, so two people registering at once on an
empty instance cannot both be the first.

``email_proved`` says whether an identity provider has shown that an account's
address belongs to the person: La Fabrique sends no confirmation mail, so a
password account's address is its holder's claim.

The default follows ISO/IEC 27001:2022 A.5.16 (an identity is created by a
decision) and NIST SP 800-53 AC-2.
"""

from __future__ import annotations

from logging_config import setup_logger
from models import CompanyInvitation, SsoConnection, SsoIdentity, User
from sqlmodel import Session, select

from services.contracts.emails import normalize_email
from services.platform import invitations, locks, sso_domains

logger = setup_logger("fabrique-registration")

OPEN, INVITE, CLOSED = "open", "invite", "closed"

MESSAGES = {
    "registration_closed": (
        "This instance does not take registrations: sign in with your "
        "company's single sign-on."
    ),
    "invitation_required": (
        "This instance needs an invitation to create an account: open the "
        "link you were sent."
    ),
    "invitation_invalid": (
        "This invitation cannot be used with this address: it was sent to "
        "another one, was already used or has expired."
    ),
}


class RegistrationRefused(Exception):
    """A registration the mode does not allow; ``code`` says why."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
        self.message = MESSAGES[code]


def mode() -> str:
    from config import settings

    return settings.REGISTRATION_MODE


def has_accounts(session: Session) -> bool:
    return session.exec(select(User.id).limit(1)).first() is not None


def open_to_anyone(session: Session) -> bool:
    """Whether someone without an invitation may register now."""
    current = mode()
    return current == OPEN or (current == INVITE and not has_accounts(session))


def _refuse(code: str) -> RegistrationRefused:
    logger.info("Registration refused: %s", code)  # never the address
    return RegistrationRefused(code)


def _invited(session: Session, email: str, token: str) -> bool:
    invitation: CompanyInvitation | None = invitations.by_token(session, token)
    return (
        invitation is not None
        and invitation.email == normalize_email(email)
        and invitation.status == invitations.PENDING
        and not invitations.is_expired(invitation)
    )


def check(session: Session, email: str, token: str | None) -> bool:
    """Whether *email* may register now, or ``RegistrationRefused``. Returns
    ``True`` when it would be the instance's first account: the caller then
    calls ``claim_first`` in the transaction of the insert.

    The invitation is not used up here: the person accepts it once signed in.
    """
    current = mode()
    if current == OPEN:
        return False
    if current == CLOSED:
        raise _refuse("registration_closed")
    if token:
        if not _invited(session, email, token):
            raise _refuse("invitation_invalid")
        return False
    if has_accounts(session):
        raise _refuse("invitation_required")
    return True


def claim_first(session: Session) -> None:
    """Hold the instance's first registration to the end of the transaction;
    ``RegistrationRefused`` when another one was committed meanwhile."""
    locks.in_transaction(session, locks.REGISTRATION)
    if has_accounts(session):
        session.rollback()
        raise _refuse("invitation_required")


def email_proved(session: Session, user: User) -> bool:
    """Whether an identity provider asserted *user*'s address, in a domain its
    company proved by DNS (a legacy domain's grace does not count, as when an
    identity is linked: ``sso_link``)."""
    address = normalize_email(user.email or "")
    rows = session.exec(
        select(SsoIdentity.email, SsoConnection.company_id)
        .join(SsoConnection, SsoConnection.id == SsoIdentity.connection_id)
        .where(SsoIdentity.user_id == user.id, SsoConnection.enabled == True)
    ).all()
    for email, company_id in rows:
        if normalize_email(email or "") != address:
            continue
        domain = sso_domains.find(session, company_id, address.rsplit("@", 1)[-1])
        if domain is not None and domain.status == "verified":
            return True
    return False
