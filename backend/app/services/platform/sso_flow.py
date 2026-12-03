"""The SSO sign-in: start, callback, handoff, and the password policy.

``start`` finds the company's connection (by its slug or an email domain),
stores a one-time ``state`` (hashed) with the PKCE verifier, the nonce and a
hash of a browser binding the router puts in an HttpOnly cookie, and returns
the provider's authorization URL. ``complete`` consumes that state exactly
once, checks the binding, exchanges the code, has ``oidc`` validate the ID
token, resolves the person and returns a one-time handoff code the frontend
exchanges for the same access token the password login issues.

Identity is ``(issuer, sub)``, never the email (after AixleHQ/flow's
identity resolver, AD-3): the email links an existing account once, only in
an allowed domain the company verified by DNS (``sso_domains``) and only
when the account belongs to this company alone (``resolve_identity`` says
why). The role always comes from the company's
membership, never from a claim; a new member gets the connection's default
role, never Owner. Each completed callback writes one audit row with what
the provider asserted and the outcome.

When the connection maps groups to teams, ``sso_group_sync.apply_sign_in``
sets the person's SSO-managed team memberships from the token's claim in the
same transaction (issue #703); a link from inside a session never does. The
sign-in also records the directory's id of the person from the validated
token (``directory_id``), which the directory group sync asks the directory
by (issue #716); it calls no directory and reads none of the sync's state.

The same callback also finishes a link begun inside a signed-in session
(``sso_link``): ``take_state`` consumes either kind of state, and
``authorization_url`` and ``exchange_claims`` are shared with it.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from models import CompanyMember, SsoConnection, SsoFlowState, SsoIdentity, User
from sqlalchemy import delete, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from services.platform import (
    oidc,
    scim_marks,
    sso_connections,
    sso_domains,
    sso_group_sync,
)
from services.platform.agent_service import AgentService

STATE_TTL = timedelta(minutes=10)
HANDOFF_TTL = timedelta(seconds=60)
SCOPES = "openid email profile"
MAX_NAME_CHARS = 200


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _settings():
    from config import settings

    return settings


def find_connection(session: Session, key: str) -> SsoConnection:
    """The enabled connection a slug, an email or a domain names."""
    key = (key or "").strip().lower()
    if not key or len(key) > 254:
        raise oidc.SsoError("unknown_connection")
    row = session.exec(
        select(SsoConnection).where(
            SsoConnection.slug == key,
            SsoConnection.enabled == True,
        )
    ).first()
    if row is not None:
        return row
    domain = key.rsplit("@", 1)[-1]
    matches = [
        conn
        for conn in session.exec(
            select(SsoConnection).where(SsoConnection.enabled == True)
        ).all()
        if domain in (conn.allowed_domains or [])
    ]
    # An unverified listing proves nothing: when several companies list the
    # domain, the one that may use it (verified, or in its grace) is meant.
    if len(matches) > 1:
        matches = [
            c for c in matches if sso_domains.usable(session, c.company_id, domain)
        ]
    if len(matches) != 1:
        raise oidc.SsoError("unknown_connection")
    return matches[0]


def start(session: Session, key: str) -> tuple[str, str]:
    """The provider's authorization URL and the browser binding to set."""
    conn = find_connection(session, key)
    binding = secrets.token_urlsafe(32)
    return authorization_url(session, conn, "login", _hash(binding)), binding


def authorization_url(
    session: Session,
    conn: SsoConnection,
    kind: str,
    binding_hash: str,
    user_id: int | None = None,
) -> str:
    """Store a one-time ``state`` of *kind* (with the PKCE verifier, the nonce
    and *binding_hash*) and return the provider's authorization URL for it."""
    discovery = oidc.discover(conn.issuer)
    session.exec(delete(SsoFlowState).where(SsoFlowState.expires_at < _now()))
    state, nonce = (secrets.token_urlsafe(32) for _ in range(2))
    verifier, challenge = oidc.pkce_pair()
    session.add(
        SsoFlowState(
            kind=kind,
            key_hash=_hash(state),
            connection_id=conn.id,
            user_id=user_id,
            nonce=nonce,
            code_verifier=verifier,
            binding_hash=binding_hash,
            expires_at=_now() + STATE_TTL,
        )
    )
    session.commit()
    endpoint = discovery["authorization_endpoint"]
    query = urlencode(
        {
            "response_type": "code",
            "client_id": conn.client_id,
            "redirect_uri": sso_connections.redirect_uri(),
            "scope": SCOPES,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"


def _consume(
    session: Session, kinds: tuple[str, ...], value: str | None
) -> SsoFlowState | None:
    """The row for *value*, deleted: whoever deletes it is the only one to use it."""
    if not value or len(value) > 512:
        return None
    row = session.exec(
        select(SsoFlowState).where(
            SsoFlowState.kind.in_(kinds), SsoFlowState.key_hash == _hash(value)
        )
    ).first()
    if row is None:
        return None
    deleted = session.exec(delete(SsoFlowState).where(SsoFlowState.id == row.id))
    session.commit()
    return row if deleted.rowcount == 1 else None


def _audit(
    session: Session,
    conn: SsoConnection,
    outcome: str,
    claims: dict | None = None,
    user_id: int | None = None,
    **extra,
) -> None:
    observed = None
    if claims is not None:
        observed = {
            "issuer": claims.get("iss"),
            "subject": claims.get("sub"),
            "email": claims.get("email"),
            "email_verified": claims.get("email_verified"),
        }
    AgentService().audit_interaction(
        session=session,
        company_id=conn.company_id,
        interaction_id=f"sso:{conn.id}",
        agent_id=f"sso:{conn.issuer}",
        action="sso_sign_in",
        details={"connection_id": conn.id, "observed_claims": observed},
        result={"outcome": outcome, "user_id": user_id, **extra},
        decision_signature=None,
        cost_tokens=0,
    )


def take_state(session: Session, state: str | None) -> SsoFlowState:
    """The sign-in or link ``state`` row, consumed: it can be used once.
    Whoever finishes it checks ``fresh`` first, so an expired link state is
    reported where the link began."""
    if not state:
        raise oidc.SsoError("missing_state")
    row = _consume(session, ("login", "link"), state)
    if row is None:
        raise oidc.SsoError("invalid_state", "state unknown or already used")
    return row


def fresh(row: SsoFlowState) -> None:
    if row.expires_at < _now():
        raise oidc.SsoError("state_expired")


def exchange_claims(
    conn: SsoConnection, row: SsoFlowState, code: str | None, error: str | None
) -> dict:
    """The provider's validated ID token claims for the *code* of *row*'s flow:
    the code exchanged with the PKCE verifier, the token checked by ``oidc``
    (signature, issuer, audience, expiry, nonce, ``email_verified``)."""
    if error:
        raise oidc.SsoError("idp_denied", "the provider returned an error")
    if not code:
        raise oidc.SsoError("missing_code")
    discovery = oidc.discover(conn.issuer)
    answer = oidc.exchange_code(
        discovery,
        code=code,
        redirect_uri=sso_connections.redirect_uri(),
        code_verifier=row.code_verifier or "",
        client_id=conn.client_id,
        client_secret=sso_connections.client_secret(conn),
    )
    return oidc.validate_id_token(
        answer["id_token"],
        discovery=discovery,
        client_id=conn.client_id,
        nonce=row.nonce or "",
    )


def complete(
    session: Session,
    *,
    state: str | None,
    code: str | None,
    error: str | None,
    binding: str | None,
) -> str:
    """The handoff code for a valid sign-in callback; ``SsoError`` otherwise."""
    row = take_state(session, state)
    if row.kind != "login":
        raise oidc.SsoError("invalid_state", "not a sign-in state")
    return finish_login(session, row, code=code, error=error, binding=binding)


def finish_login(
    session: Session,
    row: SsoFlowState,
    *,
    code: str | None,
    error: str | None,
    binding: str | None,
) -> str:
    """The handoff code for the consumed sign-in *row*; ``SsoError`` otherwise."""
    fresh(row)
    if not binding or not hmac.compare_digest(_hash(binding), row.binding_hash or ""):
        raise oidc.SsoError("state_mismatch", "state was issued to another browser")
    conn = session.get(SsoConnection, row.connection_id)
    if conn is None or not conn.enabled:
        raise oidc.SsoError("unknown_connection")
    claims = None
    try:
        claims = exchange_claims(conn, row, code, error)
        user, outcome, cleared = resolve_identity(session, conn, claims)
        session.flush()
    except IntegrityError:
        # A link of this account at this provider won the race since the check.
        session.rollback()
        _audit(session, conn, "refused:identity_conflict", claims)
        raise oidc.SsoError("identity_conflict") from None
    except oidc.SsoError as exc:
        session.rollback()
        _audit(session, conn, f"refused:{exc.code}", claims)
        raise
    # The group mapping (issue #703): in this transaction, committed with the
    # ``sso_sign_in`` row below or rolled back with it.
    sso_group_sync.apply_sign_in(session, conn, user, claims)
    handoff = secrets.token_urlsafe(32)
    session.add(
        SsoFlowState(
            kind="handoff",
            key_hash=_hash(handoff),
            user_id=user.id,
            connection_id=conn.id,
            expires_at=_now() + HANDOFF_TTL,
        )
    )
    _audit(session, conn, outcome, claims, user.id, password_cleared=cleared)
    return handoff


def linked_at(session: Session, user_id: int, issuer: str) -> SsoIdentity | None:
    """The account's identity at *issuer*, if any: one per account and provider
    (the unique index ``ux_sso_identities_user_issuer`` backs this check)."""
    return session.exec(
        select(SsoIdentity).where(
            SsoIdentity.user_id == user_id, SsoIdentity.issuer == issuer
        )
    ).first()


def _memberships(session: Session, user_id: int) -> dict[int, str]:
    rows = session.exec(
        select(CompanyMember.company_id, CompanyMember.human_role).where(
            CompanyMember.user_id == user_id
        )
    ).all()
    return {company_id: role for company_id, role in rows}


def resolve_identity(
    session: Session, conn: SsoConnection, claims: dict
) -> tuple[User, str, bool]:
    """The account behind validated *claims*, its outcome, whether its
    password was cleared. Nothing is written until every refusal is past.

    A company's provider is trusted only for that company: any Owner can
    point a connection at a provider they run and list any domain. So an
    existing account is linked by email only when it belongs to this company
    alone (an Owner invited it, and no other company would be reached
    through it), and it becomes SSO-only (its password cleared) unless it is
    an Owner here, whose password is the break-glass path. Auto-join creates
    new accounts; it never adopts an existing one.
    """
    email = claims.get("email")
    if not isinstance(email, str) or "@" not in email:
        raise oidc.SsoError("email_missing", "the provider sent no email")
    email = email.strip().lower()
    if email.rsplit("@", 1)[1] not in (conn.allowed_domains or []):
        raise oidc.SsoError("domain_not_allowed")
    # The connection's issuer, which the token was validated against: one
    # spelling per provider even where it issues two (Google).
    issuer, subject = conn.issuer, str(claims["sub"])
    identity = session.exec(
        select(SsoIdentity).where(
            SsoIdentity.issuer == issuer, SsoIdentity.subject == subject
        )
    ).first()
    user = None
    if identity is not None:
        user = session.get(User, identity.user_id)
        if user is None:
            raise oidc.SsoError("account_missing")
        outcome = "signed_in"
    else:
        user = session.exec(select(User).where(func.lower(User.email) == email)).first()
        outcome = "linked" if user is not None else "created"
    # Only a domain the company proved by DNS (or a legacy one in its grace)
    # lets the provider's email create or link an account; an identity
    # already linked keeps signing in, so a lapsed record locks no one out.
    if outcome != "signed_in" and not sso_domains.usable(
        session, conn.company_id, email.rsplit("@", 1)[1]
    ):
        raise oidc.SsoError(
            "domain_unverified", "the email's domain is not verified by DNS"
        )
    roles = _memberships(session, user.id) if user is not None else {}
    member = conn.company_id in roles
    if outcome == "linked":
        if not member:
            raise oidc.SsoError(
                "account_exists",
                "an account with this email exists outside the company",
            )
        if set(roles) != {conn.company_id}:
            raise oidc.SsoError(
                "link_refused", "the account belongs to other companies too"
            )
        if linked_at(session, user.id, issuer) is not None:
            raise oidc.SsoError(
                "identity_conflict", "the account is linked to another subject"
            )
    if not member and not conn.auto_join:
        raise oidc.SsoError("not_a_member", "not a member and auto-join is off")
    # Deprovisioned over SCIM (issue #717): auto-join does not undo it.
    if (
        not member
        and user is not None
        and scim_marks.deprovisioned(session, conn.id, user.id)
    ):
        raise oidc.SsoError("not_a_member", "deprovisioned by the provider over SCIM")

    cleared = False
    if user is None:
        name = claims.get("name")
        user = User(
            email=email,
            full_name=(name if isinstance(name, str) and name.strip() else email)[
                :MAX_NAME_CHARS
            ],
            password_hash="",  # SSO-only: no password verifies against it
        )
        session.add(user)
        session.flush()
    if identity is None:
        identity = SsoIdentity(
            user_id=user.id, connection_id=conn.id, issuer=issuer, subject=subject
        )
    if not member:
        session.add(
            CompanyMember(
                company_id=conn.company_id,
                user_id=user.id,
                human_role=conn.default_role,
            )
        )
    if outcome == "linked" and user.password_hash and roles[conn.company_id] != "Owner":
        user.password_hash = ""
        cleared = True
        session.add(user)
    identity.email = email
    identity.last_login_at = _now()
    identity.directory_id = directory_id(conn, claims)
    session.add(identity)
    return user, outcome, cleared


def directory_id(conn: SsoConnection, claims: dict) -> str | None:
    """The directory's immutable id of the person in validated *claims*, for
    the directory group sync (issue #716): Entra's ``oid``, only when the
    token's ``tid`` is the connection's tenant; Google's ``sub``, which is
    the Directory API's user id. Read from the token, never fetched."""
    if conn.preset == "entra":
        oid, tid = claims.get("oid"), claims.get("tid")
        if (
            isinstance(oid, str)
            and isinstance(tid, str)
            and sso_connections.TENANT_RE.match(oid.lower())
            and conn.tenant
            and tid.lower() == conn.tenant.lower()
        ):
            return oid.lower()
        return None
    if conn.preset == "google":
        subject = claims.get("sub")
        if (
            isinstance(subject, str)
            and subject.isascii()
            and subject.isdigit()
            and len(subject) <= 64
        ):
            return subject
        return None
    return None


def exchange_handoff(session: Session, code: str | None) -> User:
    """The account a one-time handoff code was issued to."""
    row = _consume(session, ("handoff",), code)
    if row is None or row.expires_at < _now() or row.user_id is None:
        raise oidc.SsoError("invalid_handoff")
    user = session.get(User, row.user_id)
    if user is None:
        raise oidc.SsoError("invalid_handoff")
    return user


def owner_has_signed_in(session: Session, conn: SsoConnection) -> bool:
    """Whether an Owner of the company has an identity through *conn*: the
    proof the connection works before the company may depend on it."""
    owners = select(CompanyMember.user_id).where(
        CompanyMember.company_id == conn.company_id,
        CompanyMember.human_role == "Owner",
    )
    return (
        session.exec(
            select(SsoIdentity.id).where(
                SsoIdentity.connection_id == conn.id,
                SsoIdentity.issuer == conn.issuer,
                SsoIdentity.user_id.in_(owners),
            )
        ).first()
        is not None
    )


def break_glass_emails() -> set[str]:
    """The operator's break-glass list (``SSO_BREAK_GLASS_EMAILS``), lowercased."""
    return {
        e.strip().lower()
        for e in str(_settings().SSO_BREAK_GLASS_EMAILS).split(",")
        if e.strip()
    }


def _break_glass_email(email: str | None) -> bool:
    return (email or "").lower() in break_glass_emails()


def _break_glass(user: User) -> bool:
    return _break_glass_email(user.email)


def members_refused_password(session: Session, company_id: int) -> list[int]:
    """The members of *company_id* whose password sign-in a requirement of
    SSO refuses: everyone but the Owners on the break-glass list. Their
    password-started sessions end when the requirement takes effect."""
    rows = session.exec(
        select(CompanyMember.user_id, CompanyMember.human_role, User.email)
        .join(User, User.id == CompanyMember.user_id)
        .where(CompanyMember.company_id == company_id)
    ).all()
    return [
        user_id
        for user_id, role, email in rows
        if not (role == "Owner" and _break_glass_email(email))
    ]


def _sso_requirements(session: Session, user: User) -> list[tuple[SsoConnection, str]]:
    """The enabled connections requiring SSO of *user*'s companies, with the
    user's role in each."""
    return list(
        session.exec(
            select(SsoConnection, CompanyMember.human_role)
            .join(CompanyMember, CompanyMember.company_id == SsoConnection.company_id)
            .where(
                CompanyMember.user_id == user.id,
                SsoConnection.enabled == True,
                SsoConnection.require_sso == True,
            )
        ).all()
    )


def password_refused(session: Session, user: User) -> bool:
    """Whether a requirement of SSO refuses *user*'s password sign-in."""
    rows = _sso_requirements(session, user)
    return bool(rows) and (
        not _break_glass(user) or any(role != "Owner" for _, role in rows)
    )


def check_password_login(session: Session, user: User) -> None:
    """Refuse a password sign-in for a member of a company that requires SSO,
    unless the operator listed this Owner for break-glass; audit that use."""
    if password_refused(session, user):
        raise oidc.SsoError("sso_required")
    for conn, _ in _sso_requirements(session, user):
        AgentService().audit_interaction(
            session=session,
            company_id=conn.company_id,
            interaction_id=f"sso:{conn.id}",
            agent_id=f"human:{user.email}",
            action="sso_break_glass_login",
            details={"connection_id": conn.id, "user_id": user.id},
            result={"outcome": "password_sign_in_allowed"},
            decision_signature=None,
            cost_tokens=0,
        )
