"""Failed password sign-ins as security signals (issue #836; OWASP ASVS 5.0
V16.3, NIST SP 800-92, OWASP WSTG-ATHN-03).

``login_throttle`` decides; this module records what it decided, in three
places an operator can read:

- ``/metrics``: ``fabrique_login_failures_total{reason}`` counts each refused
  sign-in on ``POST /v1/auth/login`` by a fixed reason, ``bad_credentials``
  (unknown email, password-less account or wrong password: one reason, so
  the counter does not tell an observer which of the three happened;
  ``SECURITY.md`` §3.1), ``locked`` (refused before the password was
  checked because the account's backoff runs) and ``rate_limited`` (the
  per-address limit, slowapi). ``fabrique_login_lockouts_total`` counts each
  backoff lock started. No label names an email, an address or a user.
- the log: one ``WARNING`` line per lock started, naming the account by its
  user id when one exists, otherwise by the first 12 hex digits of the
  sha256 of the normalised email (``account_ref``); never the password or
  the email itself.
- the audit chain: one ``login_backoff_locked`` row per company of an
  existing account whose sign-in a lock started on (or one outside any
  chain when it has none). It is written after the answer is sent
  (``audit_lock`` runs as the response's background task), so a lock costs
  the request the same time whether the email has an account or not.

Every lock is preceded by ``LOGIN_FAILURES_BEFORE_BACKOFF`` failures and a
locked account is refused before its password is checked, so the log lines
and audit rows of one account are bounded by the backoff itself.
"""

from __future__ import annotations

import hashlib

from logging_config import logger
from models import CompanyMember
from prometheus_client import Counter
from sqlmodel import Session, select

from services.platform.agent_service import AgentService

REASONS = ("bad_credentials", "locked", "rate_limited")
LOCKED_ACTION = "login_backoff_locked"
LOGIN_PATH = "/v1/auth/login"

LOGIN_FAILURES = Counter(
    "fabrique_login_failures_total",
    "Refused password sign-ins, by reason",
    ["reason"],
)
LOGIN_LOCKOUTS = Counter(
    "fabrique_login_lockouts_total",
    "Per-account password sign-in backoff locks started",
)

for _reason in REASONS:
    LOGIN_FAILURES.labels(reason=_reason)


def account_ref(email: str, user_id: int | None) -> str:
    """Pure: how a log line names the account, never by its email."""
    if user_id is not None:
        return f"user:{user_id}"
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
    return f"email-sha256:{digest[:12]}"


def record_failure(reason: str) -> None:
    """Count one refused sign-in; a reason outside ``REASONS`` is ignored."""
    if reason in REASONS:
        LOGIN_FAILURES.labels(reason=reason).inc()


def lock_started(
    email: str, user_id: int | None, lock_seconds: int, client: str | None
) -> None:
    """Count and log a backoff lock that a failed sign-in just started."""
    LOGIN_LOCKOUTS.inc()
    logger.warning(
        "security_event=%s account=%s lock_seconds=%d client=%s",
        LOCKED_ACTION,
        account_ref(email, user_id),
        lock_seconds,
        client or "unknown",
    )


def _engine():
    from database import engine

    return engine


def audit_lock(user_id: int, lock_seconds: int) -> None:
    """Write the lock's audit rows in a session of its own; a failure is
    logged, never raised (the answer has already been sent)."""
    try:
        with Session(_engine()) as session:
            companies = sorted(
                set(
                    session.exec(
                        select(CompanyMember.company_id).where(
                            CompanyMember.user_id == user_id
                        )
                    ).all()
                )
            )
            for company_id in companies or [None]:
                AgentService().audit_interaction(
                    session=session,
                    company_id=company_id,
                    interaction_id=f"user:{user_id}",
                    agent_id=f"user:{user_id}",
                    action=LOCKED_ACTION,
                    details={"user_id": user_id},
                    result={"outcome": "locked", "lock_seconds": lock_seconds},
                    decision_signature=None,
                    cost_tokens=0,
                    commit=False,
                )
            session.commit()
    except Exception as exc:  # noqa: BLE001 - a signal must not break sign-in.
        logger.error(
            "security_event=%s audit failed for user:%s (%s)",
            LOCKED_ACTION,
            user_id,
            type(exc).__name__,
        )
